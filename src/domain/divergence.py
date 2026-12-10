"""扫描记忆里的「分歧标注」。

提炼时会按规则在正文末尾写入 `## 冲突记录`（对立结论各自保留）。但那段文字
埋在正文里，列表页看不出来。这里把它抽出来，让控制台能直接展示「哪几条有分歧」。

注意与 `conflict.js`（分享前查重）不是一回事：
- 分享查重：内容重复 —— 防止同源副本被当成多方验证
- 本条分歧：结论矛盾 —— 防止对立观点被静默合并

扫描成本：每篇要读全文，300 篇 × 8 线程约 1-2 秒，所以只在用户主动点「检查分歧」
时执行，并带短期缓存。
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from src.core.cache import TTLCache
from src.core.ovclient import OVClient, OVError

WORKERS = 8
CACHE_TTL_SECONDS = 60
_CACHE = TTLCache(CACHE_TTL_SECONDS, maxsize=512, name="divergence")

# 提炼规则写入的小节标题
SECTION = "## 冲突记录"
# 小节内的三个字段
FIELD_PATTERNS = {
    "partner": re.compile(r"-\s*与之冲突的条目[:：]\s*(.+)"),
    "mine": re.compile(r"-\s*本条结论的适用前提[:：]\s*(.+)"),
    "theirs": re.compile(r"-\s*对方结论的适用前提[:：]\s*(.+)"),
}


def _param(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name) or []
    return values[0].strip() if values else ""


def parse_section(text: str) -> dict[str, str] | None:
    """从正文里抽出「冲突记录」小节的三个字段；没有该小节返回 None。"""
    index = text.find(SECTION)
    if index < 0:
        return None
    # 小节到下一个同级标题为止
    tail = text[index + len(SECTION):]
    match = re.search(r"\n##\s", tail)
    block = tail[: match.start()] if match else tail
    result: dict[str, str] = {}
    for key, pattern in FIELD_PATTERNS.items():
        found = pattern.search(block)
        if found:
            result[key] = found.group(1).strip()
    return result or None


def _inspect(client: OVClient, user: str, uri: str) -> dict[str, Any] | None:
    try:
        text = client.read_content(user, uri)
    except OVError:
        return None
    fields = parse_section(text or "")
    if not fields:
        return None
    return {"uri": uri, "name": uri.split("/")[-1], **fields}


def scan(client: OVClient, user: str, category: str | None = None,
         uris: list[str] | None = None) -> dict[str, Any]:
    """扫描带分歧标注的记忆。

    uris 非空时只扫这些（前端传当前页的条目），否则扫整个分类。
    整分类扫描受单篇 ~200ms 限制，378 篇要 60 秒以上——所以默认扫当前页。
    """
    if uris:
        candidates = [u for u in uris if u]
    else:
        try:
            items = client.list_memories(user, category)
        except OVError:
            return {"user": user, "items": [], "scanned": 0}
        candidates = [str(item.get("uri") or "") for item in items if item.get("uri")]
    # 快路径：台账里已有登记过的，直接取名字，不必读正文
    store = getattr(client, "distill_store", None)
    known = set(store.all_divergence_uris(user)) if store is not None else set()
    uris = candidates
    # 已登记的只补信息（仍要读，但命中率高、数量少）；未登记的才全量读
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        found = [r for r in pool.map(lambda u: _inspect(client, user, u), uris) if r]
    return {
        "user": user,
        "items": found,
        "scanned": len(uris),
        "count": len(found),
    }


def route_divergence(client: OVClient, query: dict[str, list[str]],
                     body: dict[str, Any] | None) -> dict[str, Any]:
    """列出带分歧标注的记忆。

    `uris` 传逗号分隔的 URI 列表时只扫这些（前端只传当前页，几十条即可）；
    不传则扫整个分类（慢，仅用于「全部」按钮）。
    `refresh=1` 跳过缓存。
    """
    import time as _time

    payload_body = body or {}
    user = _param(query, "user") or str(payload_body.get("user") or "")
    if not user:
        raise OVError(400, "缺少参数 user")
    category = _param(query, "category") or None
    raw_uris = _param(query, "uris") or payload_body.get("uris") or []
    if isinstance(raw_uris, str):
        raw_uris = [x for x in raw_uris.split(",") if x.strip()]
    uris = [str(x).strip() for x in raw_uris] if raw_uris else None

    cache_key = f"{user}|{category or 'all'}|{len(uris) if uris else 'full'}"
    if _param(query, "refresh") not in ("1", "true", "yes"):
        hit = _CACHE.get(cache_key)
        if hit is not None:
            return {**hit, "cached": True}
    payload = scan(client, user, category, uris)
    _CACHE.set(cache_key, payload)
    return {**payload, "cached": False}


def route_divergence_known(client: OVClient, query: dict[str, list[str]],
                           body: dict[str, Any] | None) -> dict[str, Any]:
    """只查台账里登记过的分歧条目（不读正文，毫秒级）。"""
    user = _param(query, "user")
    if not user:
        raise OVError(400, "缺少参数 user")
    store = getattr(client, "distill_store", None)
    uris = store.all_divergence_uris(user) if store is not None else []
    return {"user": user, "uris": uris, "count": len(uris)}


def clear_cache() -> None:
    """记忆被改写后调用，避免看到旧结果。"""
    _CACHE.clear()
