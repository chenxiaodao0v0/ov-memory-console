"""增量判定：只处理「上次判定之后新增/变更的记忆」。

为什么需要：全量判定每次都要「各项目语义检索 → 并集 → 判几百条」，成本 8~14 分钟。
做成定时任务后绝大多数时间是白跑 —— 一天新增的记忆往往只有几十条。

可行性来自实测（公司环境 22 个用户）：
  · `list_tree` 用**用户自己的 key** 读 `viking://user/<u>/memories` 能拿到完整目录树，
    11418 个文件、6.5 秒（6 路并发），**每个文件都带 modTime**，且覆盖 trajectories
    （`list_memories` 看不到 trajectories，但目录树能看到）。
  · 语义检索结果**不带** modTime，所以时间水位只能靠目录树，不能靠检索。

增量与全量的分工：
  · 增量（定时任务用）：按 modTime > 水位挑新记忆，**不再走语义检索**。
    量小，可以直接把每条新记忆丢给大模型比对全部项目卡片 —— 反而没有检索漏召回的问题。
  · 全量（首次/手动/新项目）：仍走语义检索 + 并集，保证历史存量能覆盖到。
"""

from __future__ import annotations

import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from src.core.ovclient import OVClient, OVError
from src.paths import DATA

WATERMARK_FILE = "judge_watermark.json"
SCAN_WORKERS = 6
_MEMORY_URI = re.compile(r"^viking://user/([^/]+)/memories/([^/]+)/")
# 不在任何类别目录下的文件（profile.md 等）不是记忆
_META_NAMES = {"profile.md"}


def load_watermark() -> str:
    """上次判定的时间水位（服务端 modTime，ISO 串）。空串表示没跑过。"""
    try:
        raw = json.loads((DATA / WATERMARK_FILE).read_text(encoding="utf-8"))
    except Exception:                                        # noqa: BLE001
        return ""
    return str(raw.get("last_mod_time") or "")


def save_watermark(value: str) -> None:
    if not value:
        return
    try:
        (DATA / WATERMARK_FILE).write_text(
            json.dumps({"last_mod_time": value}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except OSError:
        pass


def _is_meta(uri: str) -> bool:
    base = str(uri or "").rsplit("/", 1)[-1].lower()
    return base.startswith(".") or base in _META_NAMES


def _scan_user(client: OVClient, user: str,
               stats: dict[str, Any] | None = None) -> list[tuple[str, str, str]]:
    """读一个用户的记忆目录树 → [(uri, category, modTime)]。

    stats["failed_users"] 记录扫描失败的用户数：增量靠「水位之后有没有新记忆」下判断，
    少扫一个用户就会被误判成「没有新增」，所以调用方必须知道扫描是否完整。
    """
    try:
        key = client.user_key(user)
        nodes = client.list_tree(key, f"viking://user/{user}/memories")
    except OVError:
        if stats is not None:
            stats["failed_users"] = stats.get("failed_users", 0) + 1
        return []
    out: list[tuple[str, str, str]] = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("isDir"):
            continue
        uri = str(node.get("uri") or "")
        mod_time = str(node.get("modTime") or "")
        if not uri or not mod_time or _is_meta(uri):
            continue
        found = _MEMORY_URI.match(uri)
        if not found:
            continue
        out.append((uri, found.group(2), mod_time))
    return out


def scan_memory_index(client: OVClient, *, workers: int = SCAN_WORKERS,
                      stats: dict[str, Any] | None = None
                      ) -> tuple[dict[str, tuple[str, str]], str]:
    """扫全账号的记忆目录树。

    返回 ({uri: (category, modTime)}, 最大 modTime)。
    最大 modTime 用作下一轮的**水位** —— 用服务端时间而不是本机时钟，避免时区/漂移问题。
    """
    try:
        users = [str(u.get("user_id") or "").strip() for u in client.users()]
    except OVError:
        return {}, ""
    users = [user for user in users if user]
    index: dict[str, tuple[str, str]] = {}
    latest = ""
    with ThreadPoolExecutor(max_workers=workers) as pool_exec:
        batches = list(pool_exec.map(
            lambda user: _scan_user(client, user, stats), users))
    for batch in batches:
        for uri, category, mod_time in batch:
            index[uri] = (category, mod_time)
            if mod_time > latest:
                latest = mod_time
    return index, latest


def pick_new(index: dict[str, tuple[str, str]], *, since: str,
             allowed_categories: set[str] | None = None
             ) -> list[dict[str, Any]]:
    """挑出 modTime > since 的记忆，组装成判定用的候选条目。

    `allowed_categories`：None 表示不过滤。类别名统一小写比较。
    """
    allowed = ({c.strip().lower() for c in allowed_categories}
               if allowed_categories else None)
    out: list[dict[str, Any]] = []
    for uri, (category, mod_time) in index.items():
        if since and mod_time <= since:
            continue
        if _is_meta(uri):
            continue
        if allowed is not None and category.lower() not in allowed:
            continue
        found = _MEMORY_URI.match(uri)
        if not found:
            continue
        out.append({
            "user": found.group(1),
            "entry": {"uri": uri, "category": category, "mod_time": mod_time},
            "score": 1.0,           # 增量模式没有相似度，全部等价
        })
    out.sort(key=lambda item: item["entry"]["mod_time"], reverse=True)
    return out


__all__ = ["load_watermark", "pick_new", "save_watermark", "scan_memory_index"]
