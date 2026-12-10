"""分享前的冲突检测：发现团队里已有高度相似的内容时，先提示再决定。

背景：记忆反复「读→提炼→分享」会形成回流循环——同一条经验被多人转述后
重新分享，团队目录里长出多份措辞不同的副本，数量被误当成「多方验证」。
这层检测就是为了在写入前拦住这种情况。

判定依据是 OpenViking 自己的语义检索（实测同一内容的改写版 score 0.91-0.98，
同主题不同内容 0.78-0.88，无关内容 <0.6），因此阈值取 0.90：宁可漏拦，不可误拦。

权限事实（决定了能提供哪些选项）：
- 本人目录：user:<id> = manage，可覆盖
- 他人目录：只有 group read，**无法覆盖**，所以只提供「取消 / 标注并存 / 提交裁决」
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.ovclient import OVClient, OVError, audit

# 默认相似度阈值。实测校准（2026-11-12）：
#   同一内容的个人原文 vs 团队副本 → 0.898 / 0.910 / 0.912
#   同主题不同内容 → 0.69 左右
# 所以 0.85 能稳定命中同源副本，又不会把同主题误判成重复
DEFAULT_THRESHOLD = 0.85
# 索引自动生成的摘要文件，不是用户内容，查重时跳过
SKIP_NAMES = (".overview.md", ".abstract.md", ".summary.md")
# 取内容开头多少字符作为检索 query。标题+首段最能代表「讲的是哪件事」
QUERY_PREFIX_CHARS = 400
# 送检时最多比对多少条命中（够判断即可，避免长列表）
MAX_CANDIDATES = 5
# 裁决请求的存放目录（相对于项目根）
CONFLICT_DIR = Path("conflicts")

# ── 矛盾判定 ──
# 重复检测看「像不像」（阈值 0.85），矛盾检测看「结论相反」。
# 实测同主题内容的相似度在 0.77-0.97，所以矛盾侧要把检索阈值放低到 0.72，
# 否则 0.77-0.85 之间的同主题条目会被漏掉。
DIVERGENCE_THRESHOLD = 0.72
# 结论句里的极性词：一方出现否定词、另一方没有，且主题词重合，就判为可能矛盾。
#
# 只收「否定某个做法」的词，不收「避免某个风险」的词。
# 反面教材：「先预览能避免低质量内容」和「不要坚持预览」都会被含「避免/不要」
# 判成同一极性，于是真正的对立被漏掉。所以下面单列 RISK_AVOIDANCE 并排除。
NEGATIVE_MARKERS = (
    "不要", "不应", "不该", "禁止", "不建议", "不可", "不能", "不需要",
    "不必", "无需", "切勿", "别再", "取消这个", "废弃这个", "不推荐", "反对",
)
# 「避免/防止/规避」修饰的是风险，不表达对做法的否定，判定时先从文本里剔除
RISK_AVOIDANCE = ("避免", "防止", "规避", "以免", "免得")
# 结论句常见前缀，用来定位「结论在说什么」
CONCLUSION_HEADINGS = ("## Reflect", "## Approach", "## 结论", "## 总结", "## Evidence")
# 抽结论句时最多看多少字符（避免把整篇拿来比）
CONCLUSION_CHARS = 600


def _strip_fields(text: str) -> str:
    """去掉 MEMORY_FIELDS 与 YAML 头，只留正文。"""
    import re

    body = re.sub(r"<!-- MEMORY_FIELDS.*?-->", "", text, flags=re.S)
    body = re.sub(r"\A---\n.*?\n---\n", "", body, flags=re.S)
    return body.strip()


def _query_of(text: str) -> str:
    """取正文前若干字符作为检索 query（标题与结论通常在最前面）。"""
    body = _strip_fields(text)
    return body[:QUERY_PREFIX_CHARS].replace("\n", " ").strip()


def _owner_of(uri: str) -> str | None:
    """从团队/共享 URI 推断归属成员：.../<team>/<member>/<category>/x.md"""
    parts = [p for p in str(uri).split("/") if p]
    for marker in ("team-memory", "share"):
        if marker in parts:
            index = parts.index(marker)
            rest = parts[index + 1:]
            # team-memory 下多一层团队 slug；share 下直接是成员名
            if marker == "team-memory":
                return rest[1] if len(rest) > 1 else None
            return rest[0] if rest else None
    return None


def _divergence_hits(client: OVClient, key: str, user: str, uri: str, raw: str,
                     scope_root: str, already: set[str]) -> list[dict[str, Any]]:
    """用更低的阈值再检索一遍，挑出「结论相反」的条目。

    重复检测抓的是「措辞相同」，矛盾检测抓的是「结论相反」——后者相似度往往
    只有 0.77-0.85，用 0.85 的阈值会整片漏掉。所以这里单独用 0.72 再查一次，
    再靠 __conclusion 的极性+词重合来判断是不是真对立。
    """
    query = _query_of(raw)
    if not query:
        return []
    try:
        result = client.search(key, query, target_uri=scope_root,
                               limit=MAX_CANDIDATES,
                               score_threshold=DIVERGENCE_THRESHOLD)
    except OVError:
        return []

    hits: list[dict[str, Any]] = []
    for hit in result.get("hits") or []:
        hit_uri = str(hit.get("uri") or "")
        if not hit_uri or hit_uri == uri or hit_uri in already:
            continue
        if hit_uri.split("/")[-1] in SKIP_NAMES:
            continue
        # 摘要不足以判断结论方向时跳过
        if float(hit.get("score") or 0) >= DEFAULT_THRESHOLD:
            continue                      # 已经是「重复」，不必再说成矛盾
        other = _read_text(client, key, hit_uri)
        if not other or not looks_contradictory(raw, other):
            continue
        owner = _owner_of(hit_uri)
        hits.append({
            "uri": hit_uri,
            "name": hit_uri.split("/")[-1],
            "score": round(float(hit.get("score") or 0), 3),
            "owner": owner,
            "mine": bool(owner and owner == user),
            "abstract": (hit.get("abstract") or "").strip()[:240],
            "kind": "divergence",         # 结论相反
        })
    return hits


def _read_text(client: OVClient, key: str, uri: str) -> str | None:
    """读共享区里的内容用于比对；读不到就放弃这一条。"""
    try:
        return client.read_uri(key, uri)
    except OVError:
        return None


def check(client: OVClient, user: str, uris: list[str], team_id: str | None,
          threshold: float = DEFAULT_THRESHOLD) -> dict[str, Any]:
    """对要分享的记忆做查重，返回每条的被检结果与冲突列表。"""
    key = client.user_key(user)
    target = None
    if team_id:
        team = client.team_service.store.get(team_id)
        if team is not None:
            target = client.team_service.team_uri(team.slug)
    scope_root = target or client.config.share_root

    reports: list[dict[str, Any]] = []
    for uri in uris:
        try:
            raw = client.read_uri(key, uri, raw=True)
        except OVError as exc:
            reports.append({"uri": uri, "error": exc.message, "conflicts": []})
            continue
        query = _query_of(raw)
        if not query:
            reports.append({"uri": uri, "conflicts": [], "note": "正文为空，跳过查重"})
            continue
        try:
            result = client.search(key, query, target_uri=scope_root,
                                   limit=MAX_CANDIDATES, score_threshold=threshold)
        except OVError as exc:
            reports.append({"uri": uri, "error": f"检索失败：{exc.message}", "conflicts": []})
            continue

        own_name = uri.split("/")[-1]
        conflicts: list[dict[str, Any]] = []
        for hit in result.get("hits") or []:
            hit_uri = str(hit.get("uri") or "")
            if not hit_uri or hit_uri == uri:
                continue
            # 只跳过「完全相同的那一条」，跨空间的同源副本要保留
            # （个人原文 vs 团队副本同名，正是最典型的重复来源）
            if hit_uri == uri:
                continue
            # 索引生成的摘要文件不是用户内容，不该算冲突
            if hit_uri.split("/")[-1] in SKIP_NAMES:
                continue
            owner = _owner_of(hit_uri)
            conflicts.append({
                "uri": hit_uri,
                "name": hit_uri.split("/")[-1],
                "score": round(float(hit.get("score") or 0), 3),
                "owner": owner,
                # 只有自己的内容才可能覆盖
                "mine": bool(owner and owner == user),
                "abstract": (hit.get("abstract") or "").strip()[:240],
                "kind": "duplicate",     # 高相似 = 重复
            })
        conflicts.extend(_divergence_hits(client, key, user, uri, raw,
                                          scope_root, {c["uri"] for c in conflicts}))
        reports.append({"uri": uri, "conflicts": conflicts})

    total = sum(len(r.get("conflicts") or []) for r in reports)
    audit(client.config.audit_log, {"action": "conflict_check", "user": user,
                                    "team_id": team_id, "uris": len(uris),
                                    "threshold": threshold, "found": total})
    return {"user": user, "team_id": team_id, "scope": scope_root,
            "threshold": threshold, "reports": reports, "total": total}


TARGET_KINDS = ("duplicate", "divergence")


def _normalize_target(raw: Any) -> dict[str, Any]:
    """把 target 统一成 {uri, kind}；kind 不认识就当未标注。"""
    if isinstance(raw, dict):
        uri = str(raw.get("uri") or "")
        kind = str(raw.get("kind") or "")
        return {"uri": uri, "kind": kind if kind in TARGET_KINDS else None}
    return {"uri": str(raw or ""), "kind": None}


def target_uri(raw: Any) -> str:
    """从 target 取 URI，兼容字符串与对象两种格式。"""
    if isinstance(raw, dict):
        return str(raw.get("uri") or "")
    return str(raw or "")


def target_kind(raw: Any) -> str | None:
    if isinstance(raw, dict):
        kind = str(raw.get("kind") or "")
        return kind if kind in TARGET_KINDS else None
    return None


def record(client: OVClient, user: str, uri: str, target_refs: list[Any],
           relation: str, note: str = "") -> dict[str, Any]:
    """把「这条分享与哪些内容重叠」记下来，供界面和后续审计查看。

    target_refs 允许两种形式：
        "viking://..."                      只有 URI，不知道类型（旧格式）
        {"uri": "...", "kind": "duplicate"} 带上类型，界面能区分重复/矛盾

    刻意不写进记忆文件本身：记忆正文由 OpenViking 的 schema 管理，
    强插自定义字段可能被校验拒绝。这里落一份本地台账。
    """
    normalized = [_normalize_target(x) for x in (target_refs or [])]
    # 兼容只有 URI 的旧格式
    target_refs = [x["uri"] if x["kind"] is None else x for x in normalized]
    folder = Path(client.config.audit_log).parent / CONFLICT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in uri.split("/")[-1])[:60]
    record = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "user": user,
        "uri": uri,
        "relation": relation,
        "note": note,
        "targets": target_refs,
    }
    path = folder / f"{stamp}__{safe}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    audit(client.config.audit_log, {"action": "conflict_record", "user": user,
                                    "uri": uri, "relation": relation,
                                    "targets": len(target_refs)})
    return {"ok": True, "record": record, "path": str(path)}


def load_records(client: OVClient, limit: int = 50) -> list[dict[str, Any]]:
    """读最近的冲突标注记录（供界面展示「这条标过重复」）。"""
    folder = Path(client.config.audit_log).parent / CONFLICT_DIR
    if not folder.exists():
        return []
    files = sorted(folder.glob("*.json"), reverse=True)[:limit]
    out: list[dict[str, Any]] = []
    for path in files:
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return out

# ── 矛盾判定 ──

def _conclusion_of(text: str) -> str:
    """抽取「结论段」：优先 Reflect / 结论 / 总结，其次正文末尾。

    矛盾体现在结论上，正文开头的背景描述两边往往一样，拿来比会稀释信号。
    """
    body = _strip_fields(text)
    for heading in CONCLUSION_HEADINGS:
        index = body.find(heading)
        if index < 0:
            continue
        tail = body[index + len(heading):]
        # 到下一个同级标题为止
        import re
        match = re.search(r"\n##\s", tail)
        block = tail[: match.start()] if match else tail
        block = block.strip()
        if block:
            return block[:CONCLUSION_CHARS]
    # 没有结论段就取末尾一段
    return body[-CONCLUSION_CHARS:].strip()


def _polarity_terms(text: str) -> tuple[set[str], bool]:
    """返回（去掉否定词后的实词集合, 是否含否定词）。

    核心思路：同主题的两种对立结论，去掉「不应/不要」这类词后，
    剩下的名词短语高度重合。重合高 + 一方有否定词 = 大概率结论相反。
    """
    import re

    cleaned = text
    # 先剔除「避免风险」这类修饰，它们不代表否定某个做法
    for marker in RISK_AVOIDANCE:
        cleaned = cleaned.replace(marker, " ")
    has_negative = any(marker in cleaned for marker in NEGATIVE_MARKERS)
    for marker in NEGATIVE_MARKERS:
        cleaned = cleaned.replace(marker, " ")
    # 中文没有空格分词，用「二元组」做集合：切分粒度比整句细、比分字稳。
    # 只取汉字与英文词，去掉标点、markdown 符号、数字。
    cn_runs = re.findall(r"[\u4e00-\u9fff]+", cleaned)
    terms: set[str] = set()
    for run in cn_runs:
        if len(run) == 1:
            continue
        for i in range(len(run) - 1):
            terms.add(run[i:i + 2])
    for word in re.findall(r"[A-Za-z]{3,}", cleaned):
        terms.add(word.lower())
    return terms, has_negative


def looks_contradictory(mine: str, theirs: str) -> bool:
    """启发式判断两条结论是否相反。

    判定条件（三条同时满足，宁可漏判也不误判）：
    1. 一方含否定词、另一方不含
    2. 去掉否定词后，二元组 Jaccard 重合度 ≥ 0.12（说明讲的是同一件事）
    3. 双方结论都不是空
    """
    a, neg_a = _polarity_terms(_conclusion_of(mine))
    b, neg_b = _polarity_terms(_conclusion_of(theirs))
    if not a or not b:
        return False
    if neg_a == neg_b:
        return False                      # 极性相同，不是对立
    shared = a & b
    if not shared:
        return False
    # 用 Jaccard（并集作分母）。原来用 min(len) 当前缀比较松，但否定版往往更长，
    # 分母一旦换成 min 反而被撑大导致漏判；并集对长短不对称更稳。
    overlap = len(shared) / len(a | b)
    return overlap >= 0.12
