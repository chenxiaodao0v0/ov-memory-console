"""会话搬运：把一个用户的整个会话，重放成另一个用户的会话并 commit。

为什么这么绕：OpenViking 的 commit 只能写进**调用者自己**的记忆空间——
api_key 模式下身份伪造头会被静默丢弃（`_remove_header` 注释原文：
"Silently ignore identity assertion headers in api_key mode"）。
所以不能"A 的 key 提交到 B"，只能"用 B 的 key 把 A 的会话内容重放一遍"。

实测链路（本地已验证通过）：
  读 A 的 /context → 清洗隐私占位符 → B 的 key 建会话
  → batch 写消息 → **立刻 commit** → 轮询 task

关键时序：写完必须马上 commit。中间夹杂别的操作会让消息被自动归档、
内存态清空，commit 只会返回 `skipped / no_messages`。第一次验证就是栽在这。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from src.core.ovclient import OVClient, OVError

# 跨用户无意义的私有引用占位符
PRIVACY_TOKEN = re.compile(r"\{\{ov_privacy:[^}]*\}\}")
# 会话 ID 前缀：便于事后识别「这是搬运生成的会话」
TRANSFER_PREFIX = "ovconsole-transfer-"
# 单次搬运消息上限，防止误传超大会话把 token 打爆
MAX_MESSAGES = 400
# 批量写入接口的硬上限：超过会被 400 拒绝（实测 body.messages 最多 100 条）
BATCH_LIMIT = 100
# commit 后等待抽取完成的轮询间隔与上限
POLL_SECONDS = 6
POLL_MAX_ROUNDS = 60


def list_sessions(client: OVClient, user: str, limit: int = 50) -> list[dict[str, Any]]:
    """列出某用户的会话（按消息数倒序）。

    列表接口只返回 session_id/uri/mod_time，消息数要逐个查详情。
    并发查、并只查前 limit 个，避免几百个会话时拖慢。
    """
    from concurrent.futures import ThreadPoolExecutor

    key = client.user_key(user)
    r = client._request("GET", "/api/v1/sessions", key, params={"limit": limit})
    items = r.get("sessions") if isinstance(r, dict) else r
    items = list(items or [])[:max(1, limit)]

    def enrich(s: dict[str, Any]) -> dict[str, Any]:
        sid = s.get("session_id") or ""
        row = {"session_id": sid, "message_count": 0, "commit_count": 0,
               "created_at": "", "updated_at": s.get("mod_time") or "",
               "extracted": {}}
        if not sid:
            return row
        try:
            d = client._request("GET", f"/api/v1/sessions/{sid}", key)
            row.update({
                "message_count": d.get("message_count") or 0,
                "commit_count": d.get("commit_count") or 0,
                "created_at": d.get("created_at") or "",
                "updated_at": d.get("updated_at") or row["updated_at"],
                "extracted": d.get("memories_extracted") or {},
            })
        except OVError:
            pass
        return row

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(enrich, items))
    # 有消息的排前面、消息多的靠前，空会话沉底
    rows.sort(key=lambda x: (x["message_count"], x["updated_at"]), reverse=True)
    return rows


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
                # 工具调用压成一行摘要：agent 会话大量是工具调用，全丢掉会让
                # 上下文断裂（只剩零星几句人话）；全文搬运又太大且跨用户无意义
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


def preview(client: OVClient, from_user: str, session_id: str) -> dict[str, Any]:
    """读源会话、清洗、返回可搬运的消息（不写入）。"""
    key = client.user_key(from_user)
    ctx = client._request("GET", f"/api/v1/sessions/{session_id}/context", key)
    return {"session_id": session_id, **specs_from_messages(ctx.get("messages") or [])}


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


def transfer(client: OVClient, *, from_user: str, session_id: str,
             to_user: str, max_messages: int = MAX_MESSAGES) -> dict[str, Any]:
    """执行搬运。返回目标会话 id、消息数与 commit 结果。

    注意：不可逆——会在目标用户空间生成记忆，消耗其模型额度。
    """
    if from_user == to_user:
        raise OVError(400, "源用户和目标用户不能相同")
    got = preview(client, from_user, session_id)
    specs = got["specs"][:max(1, min(max_messages, MAX_MESSAGES))]
    if not specs:
        raise OVError(400, "该会话没有可搬运的文本消息")

    to_key = client.user_key(to_user)
    # 目标会话 ID 带时间戳：同一会话多次搬运互不干扰，且能看出是搬运产物
    stamp = time.strftime("%Y%m%d%H%M%S")
    target_id = f"{TRANSFER_PREFIX}{stamp}-{session_id[:16]}"

    # ① 写消息（open 时会自动建会话）。批量接口上限 100 条，超了要分片
    written: dict[str, Any] = {}
    for start in range(0, len(specs), BATCH_LIMIT):
        chunk = specs[start:start + BATCH_LIMIT]
        written = client._request(
            "POST", f"/api/v1/sessions/{target_id}/messages/batch", to_key,
            body={"messages": chunk})

    # ② 立刻 commit —— 中间不能插别的动作，否则消息会被自动归档、内存态清空
    commit = client._request("POST", f"/api/v1/sessions/{target_id}/commit",
                            to_key, body={"keep_recent_count": 0})
    task_id = commit.get("task_id")
    if not task_id:
        raise OVError(502, f"commit 未进入抽取阶段：{json.dumps(commit, ensure_ascii=False)[:200]}")

    return {
        "target_session": target_id,
        "task_id": task_id,
        "messages": written.get("membercount") or written.get("message_count") or len(specs),
        "pending_tokens": written.get("pending_tokens"),
        "privacy_masked": got["privacy_masked"],
        "dropped_parts": got["dropped_parts"],
        "truncated": got["truncated"],
        "commit": commit,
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


def summarize(task: dict[str, Any]) -> dict[str, Any]:
    """把任务结果压成台账要的几项。"""
    result = task.get("result") or {}
    extracted = result.get("memories_extracted") or {}
    return {
        "status": task.get("status") or "unknown",
        "memory_write": extracted.get("memory_write", 0),
        "memory_edit": extracted.get("memory_edit", 0),
        "archive_uri": result.get("archive_uri") or "",
        "error": (str(task.get("error"))[:300] if task.get("error") else None),
    }
