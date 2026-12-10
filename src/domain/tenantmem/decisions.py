"""待归入台账：判定结论先落库，归入时按台账写盘（不重新调模型）。

为什么要有这张表：
    判定一次很贵（每条记忆一次模型调用），但结果原来只活在一次 HTTP 请求里。
    用户点「判定」看到待归入列表、再点「归入」时，又得从头判一遍 —— 既慢又白花钱；
    如果中间水位推进了，「待归入」的那批甚至再也进不了候选。

    `project_decisions` 以碎片 URI 为主键：同一记忆重复判定只更新结论，不会堆重复行。
    - 判定（apply=false）→ 写 pending
    - 归入（apply-pending）→ 按台账重读正文、校验摘要后写盘，**零模型调用**
    - 正文变了 → 标 stale（不静默用旧结论）
    - 全部归入成功且没有剩余 pending → 推进水位（否则这些记忆下一轮进不了候选）
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from src.core import db
from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.collector import content_hash, now_stamp
from src.domain.tenantmem.features import build_feature
from src.domain.tenantmem.project_service import (
    MemoryDecision, _store, _store_to_landing,
)

logger = logging.getLogger(__name__)

PENDING = "pending"
APPLIED = "applied"
FAILED = "failed"
STALE = "stale"

_CATEGORY = re.compile(r"^viking://user/[^/]+/memories/([^/]+)/")

_COLUMNS = ("uri", "owner", "title", "category", "project_id", "landing_kind",
            "landing_uri", "confidence", "stage", "decision_kind", "stakeholder",
            "reason", "content_hash", "mod_time", "status", "error",
            "judged_at", "applied_at")

# 这张表是「待归入台账」功能后加的：老库的 schema_version 早已写过，
# 启动检查只比版本号，看不到这张表缺失，于是页面报 UndefinedTable。
# 这里懒建表兜底（与 compose_share_cases 同一套做法），账号没 DDL 权限时
# 转成可执行的提示，而不是把 psycopg 的原始 SQL 错误甩到页面上。
_TABLE = "project_decisions"
_DDL = f"""
CREATE TABLE IF NOT EXISTS {_TABLE} (
  uri           text PRIMARY KEY,
  owner         text NOT NULL,
  title         text DEFAULT '',
  category      text DEFAULT '',
  project_id    text DEFAULT '',
  landing_kind  text NOT NULL DEFAULT 'drop',
  landing_uri   text DEFAULT '',
  confidence    double precision DEFAULT 0,
  stage         text DEFAULT '',
  decision_kind text DEFAULT '',
  stakeholder   text DEFAULT '',
  reason        text DEFAULT '',
  content_hash  text DEFAULT '',
  mod_time      text DEFAULT '',
  status        text NOT NULL DEFAULT 'pending',
  error         text DEFAULT '',
  judged_at     text DEFAULT '',
  applied_at    text DEFAULT ''
)
"""
_INDEX_DDL = (f"CREATE INDEX IF NOT EXISTS ix_pd_status"
              f" ON {_TABLE} (status, judged_at DESC)")

_table_ready = False


def ensure_table() -> None:
    """表缺失就建（幂等）。表已存在时不做任何 DDL，避免白要 DDL 权限。"""
    global _table_ready
    if _table_ready:
        return
    try:
        with db.connect() as conn:
            row = conn.execute("SELECT to_regclass(?) AS name", (_TABLE,)).fetchone()
            if row and row["name"]:
                _table_ready = True
                return
            conn.execute(_DDL)
            conn.execute(_INDEX_DDL)
    except Exception as exc:  # noqa: BLE001 - 统一转成可执行提示
        raise OVError(
            500,
            f"数据库缺表 {_TABLE}，自动建表失败（账号可能没有建表权限）："
            "请用有 DDL 权限的账号执行 python scripts/init_db.py",
        ) from exc
    _table_ready = True


def category_of(uri: str) -> str:
    found = _CATEGORY.match(str(uri or ""))
    return found.group(1) if found else ""


def row_from_decision(decision: Any, entry: dict[str, Any],
                      content_hash_value: str = "") -> dict[str, Any]:
    """把一条判定结果转成台账行。"""
    uri = str(decision.uri or entry.get("uri") or "")
    return {
        "uri": uri,
        "owner": str(decision.owner or ""),
        "title": str(decision.title or ""),
        "category": category_of(uri) or str(entry.get("category") or ""),
        "project_id": str(decision.project_id or ""),
        "landing_kind": str(decision.landing_kind or "drop"),
        "landing_uri": str(decision.landing_uri or ""),
        "confidence": float(decision.confidence or decision.probability or 0),
        "stage": str(decision.stage or ""),
        "decision_kind": str(decision.decision or ""),
        "stakeholder": str(decision.stakeholder or ""),
        "reason": str(decision.reason or ""),
        "content_hash": content_hash_value,
        "mod_time": str(entry.get("mod_time") or ""),
        "status": PENDING,
        "error": "",
        "judged_at": now_stamp(),
        "applied_at": "",
    }


def upsert(rows: list[dict[str, Any]]) -> int:
    """写 pending 台账。同一 URI 重复判定只更新结论与时间。"""
    if not rows:
        return 0
    ensure_table()
    placeholders = ",".join("?" for _ in _COLUMNS)
    updates = ",".join(f"{name}=excluded.{name}" for name in _COLUMNS if name != "uri")
    sql = (f"INSERT INTO project_decisions ({','.join(_COLUMNS)}) "
           f"VALUES ({placeholders}) ON CONFLICT (uri) DO UPDATE SET {updates}")
    with db.connect() as conn:
        for row in rows:
            conn.execute(sql, tuple(row.get(name, "") for name in _COLUMNS))
    return len(rows)


def list_pending(uris: list[str] | None = None, limit: int = 500) -> list[dict[str, Any]]:
    ensure_table()
    with db.connect() as conn:
        if uris:
            marks = ",".join("?" for _ in uris)
            rows = conn.execute(
                f"SELECT * FROM project_decisions WHERE status=? AND uri IN ({marks})"
                " ORDER BY judged_at DESC LIMIT ?", (PENDING, *uris, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM project_decisions WHERE status=? ORDER BY judged_at DESC LIMIT ?",
                (PENDING, limit)).fetchall()
    return [dict(row) for row in rows]


def pending_uris() -> set[str]:
    ensure_table()
    with db.connect() as conn:
        rows = conn.execute("SELECT uri FROM project_decisions WHERE status=?",
                            (PENDING,)).fetchall()
    return {str(row["uri"]) for row in rows}


def summary() -> dict[str, Any]:
    rows = list_pending(limit=500)
    projects: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    landings: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["landing_kind"] == "project" and row["project_id"]:
            group = by_id.get(row["project_id"])
            if group is None:
                group = {"project_id": row["project_id"], "items": []}
                by_id[row["project_id"]] = group
                projects.append(group)
            group["items"].append({"uri": row["uri"], "title": row["title"],
                                   "reason": row["reason"],
                                   "confidence": row["confidence"]})
        else:
            # 无归属（drop）与收件箱都放 labelled 里：drop 归入时自动跳过，
            # 但要让人看得见 —— 否则「待归入 N 条」会和列表条数对不上。
            kind = row["landing_kind"] or "drop"
            landings.setdefault(kind, []).append(
                {"uri": row["uri"], "title": row["title"]})
    return {
        "total": len(rows),
        "groups": projects,
        "labelled": [{"landing_kind": kind, "items": items}
                     for kind, items in landings.items()],
    }


def mark(uri: str, status: str, error: str = "") -> None:
    ensure_table()
    with db.connect() as conn:
        if status == APPLIED:
            conn.execute("UPDATE project_decisions SET status=?, error=?, applied_at=?"
                         " WHERE uri=?", (status, error, now_stamp(), uri))
        else:
            conn.execute("UPDATE project_decisions SET status=?, error=? WHERE uri=?",
                         (status, error, uri))


def discard(uris: list[str] | None = None) -> int:
    ensure_table()
    with db.connect() as conn:
        if uris:
            marks = ",".join("?" for _ in uris)
            result = conn.execute(
                f"DELETE FROM project_decisions WHERE status=? AND uri IN ({marks})",
                (PENDING, *uris))
        else:
            result = conn.execute("DELETE FROM project_decisions WHERE status=?", (PENDING,))
        return int(getattr(result, "rowcount", 0) or 0)


def apply_pending(client: OVClient, uris: list[str] | None = None) -> dict[str, Any]:
    """按台账写盘：重读正文 → 校验摘要 → 写。全程不调模型。"""
    rows = list_pending(uris)
    counts = {"applied": 0, "failed": 0, "stale": 0, "skipped": 0, "mark_failed": 0}

    def _safe_mark(uri: str, status: str, error: str = "") -> None:
        """标记台账状态；失败只记日志与计数，**绝不中断整批**。

        写 OV 已经成功，台账没更新会让这一行留在 pending，下次归入自动重试
        （OV 写入是覆盖式、内容相同即幂等）。中断整批的代价比"下次再来"大得多。
        """
        for attempt in range(3):
            try:
                mark(uri, status, error)
                return
            except Exception as exc:                         # noqa: BLE001
                if attempt >= 2:
                    counts["mark_failed"] += 1
                    logger.warning("台账标记失败（%s → %s）：%s；"
                                   "该条保持 pending，下次归入会重试",
                                   uri.rsplit("/", 1)[-1], status, exc)
                    return
                time.sleep(0.2 * (attempt + 1))
    applied_mod: list[str] = []
    # 管理员钥匙按需取：整批都是「无归属」时根本不需要写盘权限
    keys: dict[str, str] = {}

    def _keys() -> tuple[str, str]:
        if not keys:
            k, a = client.admin_key()
            keys["key"], keys["admin"] = k, a
        return keys["key"], keys["admin"]
    for row in rows:
        uri = str(row["uri"])
        owner = str(row["owner"])
        if row["landing_kind"] not in ("project", "inbox"):
            # 无归属（drop）：判定结论就是「不归集」，写盘这一步无事可做。
            # 不读正文、不写盘；记 failed 会让「失败 N 条」误导人。
            # 标 applied 是为了让它离开待归入（这条结论已经处理完了）。
            _safe_mark(uri, APPLIED, "无归属，不落档")
            counts["skipped"] += 1
            continue
        try:
            body = client.read_content(owner, uri)
        except OVError as exc:
            _safe_mark(uri, FAILED, f"读不到正文：{exc}")
            counts["failed"] += 1
            continue
        digest = content_hash(body)
        if row["content_hash"] and digest != row["content_hash"]:
            _safe_mark(uri, STALE, "正文已变更，请重新判定")
            counts["stale"] += 1
            continue
        entry = {"uri": uri, "category": row["category"] or category_of(uri),
                 "mod_time": row["mod_time"]}
        decision = MemoryDecision(
            title=str(row["title"] or ""), owner=owner, uri=uri,
            stage=str(row["stage"] or "l2"), project_id=str(row["project_id"] or ""),
            probability=float(row["confidence"] or 0),
            confidence=float(row["confidence"] or 0),
            decision=str(row["decision_kind"] or "review"),
            landing_kind=str(row["landing_kind"]), landing_uri=str(row["landing_uri"]),
            stakeholder=str(row["stakeholder"] or ""),
        )
        feature = build_feature(entry, body)
        item = {"user": owner, "entry": entry, "body": body, "score": 1.0}
        ok = False
        key, admin = _keys()
        if decision.landing_kind == "project" and decision.project_id:
            ok = _store(client, key, decision.project_id, item, feature, decision)
        elif decision.landing_kind == "inbox":
            ok = _store_to_landing(client, key, admin, item, feature, decision)
        if ok:
            _safe_mark(uri, APPLIED)
            counts["applied"] += 1
            applied_mod.append(str(row["mod_time"] or ""))
        else:
            _safe_mark(uri, FAILED, "写盘失败")
            counts["failed"] += 1

    counts["remaining"] = len(list_pending())
    counts["watermark"] = ""
    # 全部归入成功且没有剩余待归入 → 推进水位，否则这些记忆下一轮进不了候选
    if (counts["remaining"] == 0 and counts["applied"] and not counts["failed"]
            and not counts["stale"]):
        latest = max((value for value in applied_mod if value), default="")
        if latest:
            from src.domain.tenantmem import incremental as inc

            inc.save_watermark(latest)
            counts["watermark"] = latest
    return counts


__all__ = ["apply_pending", "category_of", "discard", "list_pending", "mark",
           "pending_uris", "row_from_decision", "summary", "upsert"]
