"""记忆文档的链接体检与修复。

背景：提炼会合并/改名文档，但不会回头改引用方的链接，实测改写项里 58% 的
链接指向不存在的文件。这里提供「扫描 → 映射 → 回写」的闭环：

- 目标存在：跳过
- 目标不存在但能唯一匹配到改名后的文档：改写链接
- 匹配不上：把链接降级为纯文本，不留死链

只读用户自己的记忆目录，用该用户自己的 key（admin key 读不到别人的私有记忆）。
"""

from __future__ import annotations

import difflib
from datetime import datetime
from pathlib import Path
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ovclient import OVClient, OVError, audit

LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+\.md)\)")
FIELDS_RE = re.compile(r"<!-- MEMORY_FIELDS.*?-->", re.S)
MEMORIES_ROOT = "viking://user/{user}/memories"
# 模糊匹配阈值：太高会漏配，太低会错配，0.82 实测能在改名里判对
MATCH_CUTOFF = 0.82
SCAN_WORKERS = 8
# 回写前把原文存到本地，出问题可以逐篇还原
BACKUP_DIR = Path(__file__).resolve().parent / "backups" / "linkfix"


def _strip_fields(text: str) -> str:
    return FIELDS_RE.sub("", text)


def _list_docs(client: OVClient, key: str, user: str) -> list[str]:
    try:
        nodes = client.list_tree(key, MEMORIES_ROOT.format(user=user))
    except OVError:
        return []
    return [node["uri"] for node in nodes if not node.get("isDir")]


def _resolve(target: str, names: set[str], by_stem: dict[str, str]) -> tuple[str, str]:
    """返回 (状态, 新目标)。状态：ok / renamed / dead。"""
    if target in names:
        return "ok", target
    stem = target[:-3] if target.endswith(".md") else target
    if stem in by_stem:
        return "renamed", by_stem[stem]
    best = difflib.get_close_matches(stem, list(by_stem), n=2, cutoff=MATCH_CUTOFF)
    if len(best) == 1:
        return "renamed", by_stem[best[0]]
    return "dead", target


def scan(client: OVClient, user: str, apply: bool = False,
         strip_dead: bool = True, limit: int = 0) -> dict[str, Any]:
    """扫描某用户记忆目录里的链接，可选直接回写修复。"""
    key = client.user_key(user)
    docs = _list_docs(client, key, user)
    names = {uri.split("/")[-1] for uri in docs}
    by_stem = {name[:-3] if name.endswith(".md") else name: name for name in names}

    def inspect(uri: str) -> dict[str, Any] | None:
        try:
            text = client.read_uri(key, uri, raw=True)
        except OVError:
            return None
        body = _strip_fields(text)
        matches = list(LINK_RE.finditer(body))
        if not matches:
            return None
        changes: list[dict[str, str]] = []
        fresh = body
        for match in matches:
            label, raw_target = match.group(1), match.group(2)
            target = raw_target.split("/")[-1]
            state, new_target = _resolve(target, names, by_stem)
            if state == "ok":
                continue
            if state == "dead" and apply and not strip_dead:
                continue
            changes.append({"from": target, "to": new_target if state == "renamed" else "", "state": state})
            if state == "renamed":
                fresh = fresh.replace(match.group(0), f"[{label}]({new_target})")
            else:
                # 找不到归处就把链接降级为纯文本，避免留下死链
                fresh = fresh.replace(match.group(0), label)
        if not changes:
            return None
        return {"uri": uri, "changes": changes, "fixed": False, "_fresh": fresh}

    with ThreadPoolExecutor(max_workers=SCAN_WORKERS) as pool:
        results = [item for item in pool.map(inspect, docs) if item]
    # limit 必须先切片再写：早期把 apply 放在 inspect 里，limit 只是截断返回结果，
    # 导致调用方以为只改 1 篇，实际全量都写了。
    if limit > 0:
        results = results[:limit]
    if apply:
        for item in results:
            # 护栏：cases 文件带 MEMORY_FIELDS，走 content/write 回写实测会把
            # 正文叠加成两份（2026-11-10 踩过，21 篇 case 受损后从备份还原）。
            # 这类文件只报告不写入，等找到安全的写入路径再放开。
            if "/cases/" in item["uri"]:
                item["fixed"] = False
                item["skip_reason"] = "cases 文件暂不支持自动回写（写入会重复正文）"
                item.pop("_fresh", None)
                continue
            item["fixed"] = _apply(client, key, item)

    renamed = sum(1 for r in results for c in r["changes"] if c["state"] == "renamed")
    dead = sum(1 for r in results for c in r["changes"] if c["state"] == "dead")
    if apply:
        audit(client.config.audit_log, {"action": "link_fix", "user": user,
                                        "docs": len(results), "renamed": renamed,
                                        "dead": dead,
                                        "fixed": sum(1 for r in results if r["fixed"])})
    return {
        "user": user,
        "scanned": len(docs),
        "applied": apply,
        "docs": results,
        "doc_count": len(results),
        "renamed": renamed,
        "dead": dead,
    }


def write_sync(client: OVClient, key: str, uri: str, content: str) -> None:
    """同步写入：wait=True 等写完再返回。

    坑：client.write_text 用的是 wait=False，连续写会叠加
    （实测同一文件出现两个 MEMORY_FIELDS 块）。修复类操作必须同步。
    """
    client._request("POST", "/api/v1/content/write", key,
                    body={"uri": uri, "content": content, "mode": "replace", "wait": True})


def _apply(client: OVClient, key: str, item: dict[str, Any]) -> bool:
    uri = item["uri"]
    try:
        text = client.read_uri(key, uri, raw=True)
    except OVError:
        return False
    _backup(uri, text)
    try:
        write_sync(client, key, uri, _reassemble(text, item.pop("_fresh")))
    except OVError:
        return False
    return True


def _backup(uri: str, text: str) -> None:
    """回写前把原文存一份到本地，便于逐篇还原。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", uri.split("/")[-1])[:80]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (BACKUP_DIR / f"{stamp}__{safe}.md").write_text(text, encoding="utf-8")


def _reassemble(original: str, fresh_body: str) -> str:
    """把改好的正文放回原文件，保留 MEMORY_FIELDS 元数据块。

    坑：记忆文件是「正文 + 字段块」，字段块通常在末尾。早期实现写成
    head + fresh_body + tail，而 head 本身就是正文，导致正文被写两遍
    （实测 3518 字符涨到 4576）。这里按字段块的位置显式判断，只用 fresh_body
    替换正文，绝不拼接原正文。
    """
    match = FIELDS_RE.search(original)
    if not match:
        return fresh_body
    before = original[: match.start()]
    after = original[match.end():]
    block = match.group(0)
    if not after.strip():
        return f"{fresh_body}{block}"          # 字段块在末尾（记忆文件的常规布局）
    if not before.strip():
        return f"{block}{fresh_body}"          # 字段块在开头
    return f"{fresh_body}{block}{after}"
