"""团队记忆回流：把团队空间的会话增量搬进每个成员自己的记忆空间。

口径见 `docs/TEAM-MEMORY-SCHEME.md` 第三章，团队级并发与部署见
`docs/BACKFLOW-TEAM-ROLLOUT-PLAN.md`。要点：

- **团队空间** = 团队 gateway key 对应的 user 空间（`teams.memory_user`）；
- 消息分两处：`sessions/<sid>/messages.jsonl`（live）与 `history/archive_*/messages.jsonl`
  （commit 时 OV 自动归档），必须合并后按 `created_at` 排序取增量；
- `commit` 只能写进调用者自己的空间，所以用**成员自己的 key** 重放 + 立刻 commit；
- 水位按 `(team_id, session_id, personal_user)` 记账，只搬水位之后的消息；
- 目标会话 id 由 `(团队, 会话, 成员)` 决定，重跑前先删，保证重试不叠加；
- 并发：任务落 `team_sync` 表，worker 原子领取（带租约），单成员并发受限，
  进程崩溃后租约到期自动回收重试；
- 质量：只搬**已静默**的会话，避免把进行中的半截对话蒸馏成经验。
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.core import db
from src.core.ovclient import OVClient, OVError, display_now, utc_now
from src.domain.memcopy import DEFAULT_COPY_TYPES, MemoryCopyService, MemoryCopyStore


# ---------- 会话重放底层工具 ----------
# 这些原来在 `src/domain/transfer.py`（会话搬运）。搬运入口已删除，
# 但团队回流仍然要用它们「把团队会话重放成成员自己的会话」——所以搬到这里，
# 不再保留一个只剩搬运语义的模块。
PRIVACY_TOKEN = re.compile(r"\{\{ov_privacy:[^}]*\}\}")
# 单次重放消息上限，防止超大会话把 token 打爆
MAX_MESSAGES = 400
# 批量写入接口的硬上限：超过会被 400 拒绝（实测 body.messages 最多 100 条）
BATCH_LIMIT = 100
# commit 后等待抽取完成的轮询间隔与上限
POLL_SECONDS = 6
POLL_MAX_ROUNDS = 60

# 工具输入里最有信息量的几个键，按优先级取一个作为摘要
_TOOL_INPUT_KEYS = ("description", "command", "file_path", "path", "query",
                    "pattern", "uri", "prompt")


def _tool_summary(part: dict[str, Any]) -> str:
    """把一次工具调用压成一行「[工具] 干了什么」。"""
    name = (part.get("tool_name") or "").strip()
    if not name:
        return ""
    detail = ""
    payload = part.get("tool_input") or {}
    if isinstance(payload, dict):
        for key in _TOOL_INPUT_KEYS:
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                detail = value.strip().replace("\n", " ")
                break
        if not detail and payload:
            detail = json.dumps(payload, ensure_ascii=False)[:80]
    elif isinstance(payload, str):
        detail = payload.strip()[:80]
    detail = detail[:120]
    return f"[工具 {name}] {detail}".strip() if detail else f"[工具 {name}]"


def specs_from_messages(raw: list[dict[str, Any]], *,
                        max_messages: int = MAX_MESSAGES) -> dict[str, Any]:
    """把 OV 的会话消息洗成可重放的消息：隐私占位符抹掉、工具调用压成一行。"""
    specs: list[dict[str, Any]] = []
    dropped_privacy = 0
    dropped_parts = 0
    tool_calls = 0
    for m in raw:
        parts = []
        for p in (m.get("parts") or []):
            kind = p.get("type")
            if kind == "text":
                text = p.get("text") or ""
                cleaned = PRIVACY_TOKEN.sub("[私有内容已隐去]", text)
                if cleaned != text:
                    dropped_privacy += 1
                parts.append({"type": "text", "text": cleaned})
            elif kind == "tool":
                # 工具调用压成一行摘要：全丢掉会让上下文断裂，全文搬又太大
                summary = _tool_summary(p)
                if summary:
                    tool_calls += 1
                    parts.append({"type": "text", "text": summary})
                else:
                    dropped_parts += 1
            else:
                dropped_parts += 1
        if parts:
            specs.append({"role": m.get("role") or "user", "parts": parts})

    return {
        "total_raw": len(raw),
        "usable": len(specs),
        "truncated": len(specs) > max_messages,
        "specs": specs[:max_messages],
        "privacy_masked": dropped_privacy,
        "dropped_parts": dropped_parts,
        "tool_calls": tool_calls,
        "total_chars": sum(len(p["text"]) for s in specs for p in s["parts"]),
    }


def wait_task(client: OVClient, to_user: str, task_id: str,
              rounds: int = POLL_MAX_ROUNDS) -> dict[str, Any]:
    """轮询抽取任务直到结束（同步版本，供后台线程调用）。"""
    key = client.user_key(to_user)
    last: dict[str, Any] = {}
    for _ in range(rounds):
        time.sleep(POLL_SECONDS)
        try:
            last = client._request("GET", f"/api/v1/tasks/{task_id}", key)
        except OVError:
            continue
        status = last.get("status")
        if status not in ("running", "pending", "queued", "accepted", None):
            return last
    return last or {"status": "timeout"}


# 我们自己生成的回流会话带这个前缀，下次枚举时跳过
SYNC_SESSION_PREFIX = "team-sync-"
# 内部工具存储会话（不是真实对话）不参与回流
SKIP_SESSION_PREFIXES = (SYNC_SESSION_PREFIX, "mcp-store-")

DEFAULT_INTERVAL_SECONDS = 1800
DEFAULT_CONCURRENCY = 12
DEFAULT_MEMBER_CONCURRENCY = 2
DEFAULT_MIN_IDLE_SECONDS = 1800
DEFAULT_MAX_SESSIONS = 30
DEFAULT_LEASE_SECONDS = 600
# 连续失败这么多次就不再自动重试，等人工点「重置失败记录」
MAX_ATTEMPTS = 5
# 重试退避上限（秒）
MAX_RETRY_BACKOFF = 300

ORIGIN_NOTE = "[回流] 团队「{name}」的会话 {session}，{at} 同步到你的空间。"

log = logging.getLogger("teamsync")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _epoch() -> int:
    return int(time.time())


def _safe_token(value: str, limit: int = 80) -> str:
    """会话 id 只允许小写字母、数字、连字符。"""
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:limit] or "x"


def _parse_iso(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _read_jsonl(client: OVClient, key: str, uri: str) -> list[dict[str, Any]]:
    try:
        text = client.read_uri(key, uri)
    except OVError as exc:
        if getattr(exc, "status", None) in (403, 404):
            return []
        # 会话刚提交过时 live 的 messages.jsonl 是空的，对象存储对空文件的按范围读会报
        # `Requested Range Not Satisfiable`，接口原样透出成 500。这不是错误状态：
        # 消息已经归档到 history/archive_*，由 read_session_messages 继续读。
        # 不吞掉它，回流会在「刚好提交完」的会话上直接失败——2026-11-25 实测踩到。
        if getattr(exc, "status", None) == 500 and "range" in str(getattr(exc, "message", "")).lower():
            return []
        raise
    rows: list[dict[str, Any]] = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _archive_uris(client: OVClient, key: str, base: str) -> list[str]:
    try:
        tree = client.list_tree(key, f"{base}/history")
    except OVError:
        return []
    uris = []
    for node in tree or []:
        uri = str(node.get("uri") or node.get("path") or "")
        if uri.endswith("messages.jsonl"):
            uris.append(uri)
    return sorted(uris)


def read_session_messages(client: OVClient, key: str, team_user: str,
                          session_id: str) -> list[dict[str, Any]]:
    """合并 live + 全部 archive，按时间排序并按消息 id 去重。"""
    base = f"viking://user/{team_user}/sessions/{session_id}"
    rows = _read_jsonl(client, key, f"{base}/messages.jsonl")
    for uri in _archive_uris(client, key, base):
        rows.extend(_read_jsonl(client, key, uri))
    rows.sort(key=lambda row: (row.get("created_at") or "", row.get("id") or ""))
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for row in rows:
        mid = str(row.get("id") or "")
        if mid and mid in seen:
            continue
        if mid:
            seen.add(mid)
        merged.append(row)
    return merged


class TeamSyncStore:
    """`team_sync` 台账：既是水位账本，也是并发任务队列。"""

    def _connect(self):
        """一个 with 块 = 一个事务，连接由池子管理。"""
        return db.connect()

    # ---------- 队列 ----------

    def enqueue(self, team_id: str, session_id: str, personal_user: str) -> None:
        """登记任务；已完成的会话重新排队，好让下一轮发现新增消息。"""
        now = _now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO team_sync (team_id, session_id, personal_user, updated_at)"
                " VALUES (?,?,?,?)"
                " ON CONFLICT (team_id, session_id, personal_user) DO NOTHING",
                (team_id, session_id, personal_user, now))
            conn.execute(
                "UPDATE team_sync SET status='pending', updated_at=?"
                " WHERE team_id=? AND session_id=? AND personal_user=?"
                " AND status IN ('done','empty')", (now, team_id, session_id, personal_user))

    def claim(self, worker: str, limit: int, lease_seconds: int,
              team_ids: tuple[str, ...]) -> list[dict[str, Any]]:
        """原子领取一批任务。

        SQLite 版靠 `rowid IN (SELECT rowid ... LIMIT n)` 一步完成「选中+标记」；
        PG 没有 rowid，改成按主键元组 + CTE，并用 `FOR UPDATE SKIP LOCKED`
        保证两个执行者不会领到同一行（现在只有单副本，但写法和多副本一致）。
        `RETURNING` 直接拿到本次领到的行，省掉原来「改完再按 worker 回读」那一步。
        """
        if not team_ids:
            return []
        token = f"{worker}:{uuid.uuid4().hex[:8]}"
        now, lease = _epoch(), _epoch() + lease_seconds
        with self._connect() as conn:
            rows = conn.execute(
                "WITH picked AS ("
                "  SELECT team_id, session_id, personal_user FROM team_sync"
                "  WHERE status='pending' AND next_retry_at<=? AND attempts<?"
                "    AND team_id = ANY(?)"
                "  ORDER BY updated_at LIMIT ?"
                "  FOR UPDATE SKIP LOCKED"
                ")"
                " UPDATE team_sync t"
                " SET status='running', worker=?, lease_until=?, updated_at=?"
                " FROM picked p"
                " WHERE t.team_id=p.team_id AND t.session_id=p.session_id"
                "   AND t.personal_user=p.personal_user"
                " RETURNING t.*",
                (now, MAX_ATTEMPTS, list(team_ids), limit, token, lease, _now()),
            ).fetchall()
        return [dict(row) for row in rows]

    def release_stale(self) -> int:
        """租约过期的任务（进程被 kill）回到 pending 重试。"""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE team_sync SET status='pending', worker='', lease_until=0,"
                " attempts=attempts+1, updated_at=? WHERE status='running' AND lease_until<?",
                (_now(), _epoch()))
            return cur.rowcount

    def finish(self, team_id: str, session_id: str, personal_user: str, *,
               status: str, watermark: str | None = None, messages: int | None = None,
               task_id: str | None = None, error: str = "", backoff: int = 0) -> None:
        fields = ["status=?", "worker=''", "lease_until=0", "error=?", "updated_at=?",
                  "next_retry_at=?"]
        args: list[Any] = [status, error[:200], _now(), _epoch() + backoff]
        if watermark is not None:
            fields.append("watermark=?")
            args.append(watermark)
        if messages is not None:
            fields.append("messages=?")
            args.append(messages)
        if task_id is not None:
            fields.append("task_id=?")
            args.append(task_id)
        args += [team_id, session_id, personal_user]
        with self._connect() as conn:
            conn.execute(f"UPDATE team_sync SET {', '.join(fields)}"
                         " WHERE team_id=? AND session_id=? AND personal_user=?", args)

    # ---------- 查询 ----------

    def get(self, team_id: str, session_id: str, personal_user: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM team_sync WHERE team_id=? AND session_id=? AND personal_user=?",
                (team_id, session_id, personal_user)).fetchone()
        return dict(row) if row else None

    def rows(self, team_id: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM team_sync", ()
        if team_id:
            sql, args = sql + " WHERE team_id=?", (team_id,)
        with self._connect() as conn:
            return [dict(row) for row in conn.execute(sql + " ORDER BY updated_at DESC", args)]

    def depth(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS n FROM team_sync GROUP BY status")
            return {row["status"]: row["n"] for row in rows}

    def reset_failed(self, team_id: str | None = None) -> int:
        sql = ("UPDATE team_sync SET status='pending', attempts=0, error='', next_retry_at=0"
               " WHERE status='failed'")
        args: tuple[Any, ...] = ()
        if team_id:
            sql += " AND team_id=?"
            args = (team_id,)
        with self._connect() as conn:
            return conn.execute(sql, args).rowcount


class TeamSyncService:
    """团队 → 成员的回流调度器（并发）。"""

    def __init__(self, client: OVClient, team_store: Any, sync_store: TeamSyncStore, *,
                 concurrency: int = DEFAULT_CONCURRENCY,
                 member_concurrency: int = DEFAULT_MEMBER_CONCURRENCY,
                 min_idle_seconds: int = DEFAULT_MIN_IDLE_SECONDS,
                 max_sessions: int = DEFAULT_MAX_SESSIONS,
                 max_messages: int = MAX_MESSAGES,
                 lease_seconds: int = DEFAULT_LEASE_SECONDS,
                 mode: str = "products",
                 copy_types: tuple[str, ...] = DEFAULT_COPY_TYPES,
                 copy_parallel: int = 4,
                 copy_limit: int = 300,
                 copy_prune_batch: int = 50,
                 copy_retention_days: int = 0) -> None:
        self.client = client
        self.team_store = team_store
        self.store = sync_store
        self.concurrency = max(1, int(concurrency))
        self.member_concurrency = max(1, int(member_concurrency))
        self.min_idle_seconds = max(0, int(min_idle_seconds))
        self.max_sessions = max(1, int(max_sessions))
        self.max_messages = max(1, int(max_messages))
        self.lease_seconds = max(60, int(lease_seconds))
        self.enabled = True
        self.running = False
        self.last_run_at = ""
        self.last_report: dict[str, Any] = {}
        # 调度节奏：start_scheduler 写入，summary 透给界面显示“下次回流时间”
        self.interval_seconds = 0
        self.next_run_at = 0.0
        self._lock = threading.Lock()
        # products = 复制 commit 产物（默认，零 LLM）；messages = 重放原材料（旧路径，留作 A/B）
        self.mode = str(mode or "products")
        self.memcopy: MemoryCopyService | None = None
        if self.mode == "products":
            self.memcopy = MemoryCopyService(
                client, self, MemoryCopyStore(),
                copy_types=copy_types, parallel=copy_parallel,
                per_member_limit=copy_limit, prune_batch=copy_prune_batch,
                retention_days=copy_retention_days)
        self._member_slots: dict[str, threading.Semaphore] = {}
        self._slots_lock = threading.Lock()

    # ---------- 计划 ----------

    def teams(self) -> list[Any]:
        return [team for team in self.team_store.list() if getattr(team, "memory_user", "")]

    def members_of(self, team: Any) -> list[str]:
        rows = self.team_store.members(team.team_id)
        return sorted({str(row["user_id"]) for row in rows
                       if row.get("user_id") and row["user_id"] != team.memory_user})

    def sessions_of(self, team: Any) -> list[dict[str, Any]]:
        """返回可搬的会话（跳过内部会话与仍在进行中的会话）。

        **列表接口的 `mod_time` 不能用**：实测对每个会话都返回「当前时刻」，
        连三周前的老会话也一样，于是空闲判断恒为「刚活跃过」，回流永远选不到会话
        （表现为 sessions=0，看起来像没数据）。真实时间要去会话详情里拿 `updated_at`，
        所以这里按会话逐条补查——上限 30 个，线程池并发，代价可以接受。
        """
        key = self.client.user_key(team.memory_user)
        result = self.client._request("GET", "/api/v1/sessions", key,
                                      params={"limit": self.max_sessions})
        items = result.get("sessions") if isinstance(result, dict) else result
        candidates = [item for item in (items or [])
                      if str(item.get("session_id") or "")
                      and not str(item.get("session_id") or "").startswith(SKIP_SESSION_PREFIXES)]
        if not candidates:
            return []

        def updated_at(item: dict[str, Any]) -> datetime | None:
            try:
                detail = self.client._request(
                    "GET", f"/api/v1/sessions/{item['session_id']}", key)
            except OVError:
                return None
            if isinstance(detail, dict):
                return _parse_iso(str(detail.get("updated_at") or detail.get("created_at") or ""))
            return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            stamps = list(pool.map(updated_at, candidates))

        deadline = time.time() - self.min_idle_seconds
        picked: list[dict[str, Any]] = []
        for item, stamp in zip(candidates, stamps):
            if stamp and stamp.timestamp() > deadline:
                continue
            picked.append({"session_id": str(item["session_id"]),
                           "mod_time": stamp.isoformat() if stamp else ""})
        return picked[: self.max_sessions]

    # ---------- 单任务 ----------

    def _target_session(self, team: Any, session_id: str, member: str) -> str:
        stamp = f"{team.slug or team.team_id}-{session_id[-10:]}-{member}"
        return SYNC_SESSION_PREFIX + _safe_token(stamp)

    def _member_slot(self, member: str) -> threading.Semaphore:
        with self._slots_lock:
            if member not in self._member_slots:
                self._member_slots[member] = threading.Semaphore(self.member_concurrency)
            return self._member_slots[member]

    def _delete_target(self, key: str, member: str, target: str) -> None:
        try:
            self.client.delete_path(key, f"viking://user/{member}/sessions/{target}")
        except OVError:
            pass

    def process(self, team: Any, row: dict[str, Any]) -> dict[str, Any]:
        session_id, member = row["session_id"], row["personal_user"]
        began = time.time()
        log.info("开始 %s/%s/%s", team.team_id, session_id, member)
        watermark = str(row.get("watermark") or "")
        with self._member_slot(member):
            team_key = self.client.user_key(team.memory_user)
            messages = read_session_messages(self.client, team_key, team.memory_user, session_id)
            fresh = [m for m in messages if str(m.get("created_at") or "") > watermark]
            if not fresh:
                self.store.finish(team.team_id, session_id, member, status="done")
                log.info("无新增 %s/%s/%s %.1fs", team.team_id, session_id, member,
                         time.time() - began)
                return {"status": "current", "member": member, "session_id": session_id,
                        "_row": row}

            built = specs_from_messages(fresh, max_messages=self.max_messages)
            specs = built["specs"]
            newest = max(str(m.get("created_at") or "") for m in fresh)
            if not specs:
                self.store.finish(team.team_id, session_id, member, status="empty",
                                  watermark=newest, messages=0)
                return {"status": "empty", "member": member, "session_id": session_id,
                        "_row": row}

            member_key = self.client.user_key(member)
            target = self._target_session(team, session_id, member)
            self._delete_target(member_key, member, target)
            specs.insert(0, {"role": "user", "parts": [{"type": "text", "text": ORIGIN_NOTE.format(
                name=team.name, session=session_id, at=display_now()[:19].replace("T", " "))}]})
            for start in range(0, len(specs), BATCH_LIMIT):
                self.client._request("POST", f"/api/v1/sessions/{target}/messages/batch",
                                     member_key, body={"messages": specs[start:start + BATCH_LIMIT]})
            # 写完必须立刻 commit，中间插别的动作会让消息被归档、commit 空跑
            commit = self.client._request("POST", f"/api/v1/sessions/{target}/commit",
                                          member_key, body={"keep_recent_count": 0})
            task_id = str(commit.get("task_id") or "")
            if not task_id:
                raise OVError(500, f"commit 未进入抽取：{json.dumps(commit, ensure_ascii=False)[:120]}")
            done = wait_task(self.client, member, task_id)
            ok = str(done.get("status") or "").lower() in (
                "completed", "completed_with_errors", "done", "success")
            if not ok:
                raise OVError(500, f"抽取任务未成功：{str(done.get('status') or done)[:120]}")
            self.store.finish(team.team_id, session_id, member, status="done",
                              watermark=newest, messages=len(specs), task_id=task_id)
            log.info("完成 %s/%s/%s %d 条 %.1fs", team.team_id, session_id, member,
                     len(specs), time.time() - began)
            return {"status": "done", "member": member, "session_id": session_id,
                    "messages": len(specs), "_row": row}

    # ---------- 一轮 ----------

    def collect(self) -> int:
        """把团队 × 会话 × 成员登记成 pending 任务，返回登记数。"""
        count = 0
        for team in self.teams():
            members = self.members_of(team)
            if not members:
                continue
            for session in self.sessions_of(team):
                for member in members:
                    self.store.enqueue(team.team_id, session["session_id"], member)
                    count += 1
        return count

    def _drain(self, teams: dict[str, Any], report: dict[str, Any]) -> None:
        """流式调度：完成一个就补一个，慢任务不再拖住整轮。"""
        worker = f"pool-{int(time.time() * 1000)}"
        pool = ThreadPoolExecutor(max_workers=self.concurrency,
                                  thread_name_prefix="team-sync")
        running: dict[Any, dict[str, Any]] = {}

        def submit_more() -> int:
            free = self.concurrency - len(running)
            if free <= 0:
                return 0
            rows = self.store.claim(worker, free, self.lease_seconds, tuple(teams))
            for row in rows:
                running[pool.submit(self.process, teams[row["team_id"]], row)] = row
            return len(rows)

        def settle(future: Any, row: dict[str, Any]) -> None:
            try:
                result = future.result()
                report["counts"][result["status"]] = \
                    report["counts"].get(result["status"], 0) + 1
            except Exception as exc:  # 单任务失败不影响整轮
                attempts = int(row.get("attempts") or 0) + 1
                give_up = attempts >= MAX_ATTEMPTS
                backoff = 0 if give_up else min(MAX_RETRY_BACKOFF, 30 * attempts)
                self.store.finish(
                    row["team_id"], row["session_id"], row["personal_user"],
                    status="failed" if give_up else "pending",
                    error=str(exc), backoff=backoff)
                report["errors"].append(
                    f"{row['team_id']}/{row['session_id']}/{row['personal_user']}: {exc}")
                log.warning("任务失败 %s/%s/%s: %s", row["team_id"], row["session_id"],
                            row["personal_user"], exc)

        try:
            while True:
                submit_more()
                if not running:
                    break
                done, _ = wait(list(running), timeout=5, return_when=FIRST_COMPLETED)
                for future in done:
                    settle(future, running.pop(future))
        finally:
            for future, row in list(running.items()):
                future.cancel()
            pool.shutdown(wait=False)

    def run_team(self, team_id: str) -> dict[str, Any]:
        teams = {team.team_id: team for team in self.teams() if team.team_id == team_id}
        if not teams:
            raise OVError(404, f"团队不存在或还没绑定团队记忆：{team_id}")
        return self._run_products(teams) if self.memcopy else self._run(teams)

    def run_once(self) -> dict[str, Any]:
        teams = {team.team_id: team for team in self.teams()}
        return self._run_products(teams) if self.memcopy else self._run(teams)

    def _run_products(self, teams: dict[str, Any]) -> dict[str, Any]:
        """成品复制模式的一轮：不加锁到任务级，整轮一把锁 + 与旧模式同构的报告。"""
        with self._lock:
            if self.running:
                return {"started": False, "reason": "上一轮还在跑", "last_report": self.last_report}
            self.running = True
        started = time.time()
        try:
            report = self.memcopy.run_round(teams)
        except Exception as exc:
            report = {"mode": "products", "counts": {}, "errors": [str(exc)[:200]]}
        finally:
            report["started_at"] = report.get("started_at") or utc_now()
            report["elapsed_seconds"] = report.get("elapsed_seconds") or round(time.time() - started, 1)
            report["finished_at"] = utc_now()
            self.last_run_at = report["finished_at"]
            self.last_report = report
            with self._lock:
                self.running = False
        return report

    def _run(self, teams: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.running:
                return {"started": False, "reason": "上一轮还在跑", "last_report": self.last_report}
            self.running = True
        started = time.time()
        report: dict[str, Any] = {"started_at": _now(), "teams": sorted(teams),
                                  "counts": {}, "errors": [], "workers": self.concurrency}
        try:
            report["reclaimed"] = self.store.release_stale()
            report["enqueued"] = self.collect()
            self._drain(teams, report)
        finally:
            report["queue"] = self.store.depth()
            report["elapsed_seconds"] = round(time.time() - started, 1)
            report["finished_at"] = _now()
            self.last_run_at = report["finished_at"]
            self.last_report = report
            with self._lock:
                self.running = False
        return report

    def run_async(self, team_id: str = "") -> dict[str, Any]:
        if self.running:
            return {"started": False, "reason": "上一轮还在跑", "last_report": self.last_report}
        target = (lambda: self.run_team(team_id)) if team_id else self.run_once

        def job() -> None:
            try:
                target()
            except Exception as exc:  # 后台线程里不能把异常抛出去
                self.last_report = {"started_at": _now(), "finished_at": _now(),
                                    "counts": {}, "errors": [str(exc)]}

        threading.Thread(target=job, daemon=True).start()
        return {"started": True, "team_id": team_id or None}

    # ---------- 视图 ----------

    def summary(self) -> dict[str, Any]:
        rows = self.store.rows()
        teams = []
        for team in self.teams():
            mine = [row for row in rows if row["team_id"] == team.team_id]
            teams.append({
                "team_id": team.team_id,
                "name": team.name,
                "memory_user": team.memory_user,
                "members": self.members_of(team),
                "sessions": len({row["session_id"] for row in mine}),
                "done": sum(1 for row in mine if row["status"] == "done"),
                "failed": sum(1 for row in mine if row["status"] == "failed"),
                "last_at": max((row["updated_at"] for row in mine), default=""),
                "next_run_at": self.next_run_at,
            })
        copies = self.memcopy.store.depth() if self.memcopy else {}
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "memcopies": copies,
            "running": self.running,
            "concurrency": self.concurrency,
            "member_concurrency": self.member_concurrency,
            "min_idle_seconds": self.min_idle_seconds,
            "queue": self.store.depth(),
            "last_run_at": self.last_run_at,
            "next_run_at": self.next_run_at,
            "interval_seconds": self.interval_seconds,
            "last_report": self.last_report,
            "teams": teams,
            "rows": rows[:200],
        }


def start_scheduler(service: TeamSyncService, interval_seconds: int) -> None:
    """后台定时回流：启动后先等 60 秒，避开启动瞬间的控制台初始化。"""
    if interval_seconds <= 0:
        return

    service.interval_seconds = interval_seconds
    service.next_run_at = time.time() + 60

    def loop() -> None:
        time.sleep(60)
        while True:
            # 先把“下一轮”的时间点定下来，跑的时候界面也能看到下一轮
            service.next_run_at = time.time() + interval_seconds
            try:
                if service.enabled and not service.running:
                    service.run_once()
            except Exception:
                pass
            time.sleep(interval_seconds)

    threading.Thread(target=loop, daemon=True).start()
