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
import json
from datetime import datetime
from pathlib import Path
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from src.paths import BACKUPS
from src.core.ovclient import OVClient, OVError, audit

LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+\.md)\)")
FIELDS_RE = re.compile(r"<!-- MEMORY_FIELDS.*?-->", re.S)
MEMORIES_ROOT = "viking://user/{user}/memories"
# 模糊匹配阈值：太高会漏配，太低会错配，0.82 实测能在改名里判对
MATCH_CUTOFF = 0.82
# 旧名→新名的映射阈值：低于此值不改，避免把引用指到错文档
MAPPING_CUTOFF = 0.80  # 宁可少改也不改错：错链比死链更坏
SCAN_WORKERS = 8
# 回写前把原文存到本地，出问题可以逐篇还原
BACKUP_DIR = BACKUPS / "linkfix"
# 引用索引：记录「哪篇文档引用了哪些文件名」，避免每次修复都全量读一遍
INDEX_FILE = BACKUP_DIR.parent / "linkindex.json"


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

# ---------- 提炼后的链接自动修复 ----------

def build_mapping(deleted: list[str], added: list[str]) -> dict[str, str]:
    """把「本轮被删掉的文件名」映射到「本轮新增的文件名」。

    这是整个方案的枢纽：compile 合并 = 删旧 + 建新，同一次运行里这两组是确定的，
    所以映射不靠猜。策略：
      1. 只删一个、只加一个 → 直接对应
      2. 否则按标题相似度匹配，取最像的；不足阈值就放弃（宁可不改，也不改错）
    """
    if not deleted or not added:
        return {}
    del_names = [u.split("/")[-1] for u in deleted]
    add_names = [u.split("/")[-1] for u in added]
    # 只新增了一个文件 → 这轮合并的产物就是它，被删的都指向它
    # （编译合并 N→1 是最主要的场景，靠名字相似度是匹配不上的）
    if len(add_names) == 1:
        return {name: add_names[0] for name in del_names}

    mapping: dict[str, str] = {}
    for old in del_names:
        stem = old[:-3] if old.endswith(".md") else old
        cands = [n[:-3] if n.endswith(".md") else n for n in add_names]
        # 先按整体相似度（改名但同主题）
        best = difflib.get_close_matches(stem, cands, n=1, cutoff=MAPPING_CUTOFF)
        if best:
            mapping[old] = f"{best[0]}.md"
            continue
        # 再按词元重叠（合并时标题会重写，整体相似度上不去，但领域词还在）
        winner = _best_by_tokens(stem, cands)
        if winner:
            mapping[old] = f"{winner}.md"
    return mapping


def _tokens(stem: str) -> set[str]:
    parts = re.split(r"[_\-\s./]+", stem.lower())
    return {p for p in parts if len(p) > 2}


def _best_by_tokens(stem: str, cands: list[str]) -> str | None:
    """按领域词重叠挑唯一最像的候选；有并列就放弃（宁可不改）。"""
    mine = _tokens(stem)
    if not mine:
        return None
    scored: list[tuple[float, str]] = []
    for cand in cands:
        shared = mine & _tokens(cand)
        if not shared:
            continue
        scored.append((len(shared) / len(mine), cand))
    if not scored:
        return None
    scored.sort(reverse=True)
    if len(scored) > 1 and abs(scored[0][0] - scored[1][0]) < 1e-9:
        return None
    return scored[0][1] if scored[0][0] >= 0.3 else None


def _load_index(user: str) -> dict[str, Any]:
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"user": user, "docs": {}}
    return data if data.get("user") == user else {"user": user, "docs": {}}


def _save_index(index: dict[str, Any]) -> None:
    INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)
    INDEX_FILE.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")


def _link_targets(text: str) -> list[str]:
    """正文里被引用的文件名。LINK_RE 第 2 组才是路径，第 1 组是显示文字。"""
    body = FIELDS_RE.sub("", text)
    return sorted({m.group(2).split("/")[-1] for m in LINK_RE.finditer(body)})


def _refresh_index(client: OVClient, key: str, user: str,
                   index: dict[str, Any]) -> dict[str, Any]:
    """只重读「修改时间变了」的文档，其余沿用索引里的记录。

    这是把修复耗时从「全库读一遍」降到「读几篇」的关键：目标文件被删时，
    引用它的文档本身没变，所以不需要重读。
    """
    nodes = client.list_tree(key, MEMORIES_ROOT.format(user=user))
    docs = {n["uri"]: n.get("modTime") for n in nodes if not n.get("isDir")}
    stored = index["docs"]
    fresh: dict[str, Any] = {}
    for uri, mtime in docs.items():
        old = stored.get(uri)
        if old is not None and old.get("mtime") == mtime:
            fresh[uri] = old
            continue
        try:
            text = client.read_uri(key, uri, raw=True)
        except OVError:
            continue
        fresh[uri] = {"mtime": mtime, "targets": _link_targets(text)}
    index["docs"] = fresh
    return index


def repair(client: OVClient, user: str, mapping: dict[str, str],
           dry_run: bool = True, limit: int = 0) -> dict[str, Any]:
    """按映射改写全库引用（正文 + 字段块 links），用「先删再写」落盘。

    为什么先删再写：content/write 对记忆文件是合并语义，实测同一内容写回
    会把正文叠加成两份；删除后重建才能得到干净替换。
    """
    key = client.user_key(user)
    index = _refresh_index(client, key, user, _load_index(user))
    # 只有引用了「被删文件名」的文档才需要处理，通常是个位数
    wanted = set(mapping)
    targets = [uri for uri, meta in index["docs"].items()
               if wanted & set(meta.get("targets") or [])]

    touched: list[dict[str, Any]] = []
    for uri in targets:
        try:
            text = client.read_uri(key, uri, raw=True)
        except OVError:
            continue
        fresh = text
        changes: list[dict[str, str]] = []
        for old, new in mapping.items():
            if old not in fresh:
                continue
            old_stem = old[:-3] if old.endswith(".md") else old
            new_stem = new[:-3] if new.endswith(".md") else new
            # 链接目标 + 显示文字都要改，否则出现「旧名指向新文件」
            fresh = fresh.replace(f"]({old})", f"]({new})")
            fresh = fresh.replace(f"/{old}", f"/{new}")
            fresh = fresh.replace(f"[{old_stem}]", f"[{new_stem}]")
            fresh = fresh.replace(f"[{old}]", f"[{new}]")
            con = re.sub(r'\s+', '_', old)
            if con != old:
                fresh = fresh.replace(f"]({con})", f"]({new})")
                fresh = fresh.replace(f"/{con}", f"/{new}")
            if fresh != text:
                changes.append({"from": old, "to": new})
        if not changes:
            continue
        item = {"uri": uri, "changes": changes, "applied": False}
        if not dry_run:
            name = uri.split("/")[-1]
            # 只处理 .md：写入接口对其它后缀直接拒绝，删了就回不来了
            if not name.endswith(".md"):
                item["error"] = "非 .md 文件，跳过（写入接口不支持该后缀）"
                touched.append(item)
                continue
            # 文件名含空白时写入会被规范化成下划线，等于偷偷改名，
            # 而别处的引用还指着原名 —— 直接跳过，改由人工处理。
            if re.search(r"\s", name):
                item["error"] = "文件名含空格，写入会改名，跳过"
                touched.append(item)
                continue
            _backup(uri, text)
            item["applied"] = _replace_file(client, key, uri, text, fresh, item)
        touched.append(item)
        if limit and len(touched) >= limit:
            break

    if not dry_run:
        # 被改过的文档重新记一次引用，下次判断才不会用旧数据
        for item in touched:
            if not item["applied"]:
                continue
            try:
                index["docs"][item["uri"]]["targets"] = _link_targets(
                    client.read_uri(key, item["uri"], raw=True))
            except OVError:
                index["docs"].pop(item["uri"], None)
        _save_index(index)
    if not dry_run and touched:
        audit(client.config.audit_log, {"action": "link_repair", "user": user,
                                        "docs": len(touched),
                                        "applied": sum(1 for x in touched if x["applied"])})
    return {"user": user, "dry_run": dry_run, "mapping": mapping,
            "doc_count": len(touched), "docs": touched}


def _replace_file(client: OVClient, key: str, uri: str, original: str,
                  fresh: str, item: dict[str, Any]) -> bool:
    """先删再写，并保证「写不回去就还原」，不允许出现丢文件。

    content/write 对记忆文件是合并语义（同内容写回会变成两份），
    只能删除后重建；但删除是破坏性动作，所以每步都要能兜底。
    """
    client._request("DELETE", "/api/v1/fs", key, params={"uri": uri})
    for attempt in range(3):
        try:
            write_sync(client, key, uri, fresh)
            if _exists(client, key, uri, {}):
                return True
        except OVError as exc:
            item["error"] = exc.message
        time.sleep(0.5 + attempt)
    # 写不回去：把原文还原，宁可没修也不能丢
    try:
        write_sync(client, key, uri, original)
        item["restored"] = True
    except OVError as exc:
        item["lost"] = True
        item["error"] = f"还原失败: {exc.message}"
    return False


def _exists(client: OVClient, key: str, uri: str, uri_by_name: dict[str, str]) -> bool:
    try:
        client.read_uri(key, uri, raw=True)
        return True
    except OVError:
        return False
