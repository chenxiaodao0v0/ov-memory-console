"""项目判定引擎 · search（自 project_service.py 拆出）。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from src.core.ovclient import OVClient, OVError
from typing import Any
import re
from src.domain.tenantmem.collector import parse_header
from src.domain.tenantmem.projects import MEMORY_SUBDIR, project_uri
from src.domain.tenantmem.rules import match_alias
from .settings import JUDGE_LIMIT, SEARCH_PER_USER, SEARCH_WORKERS, _PRIVACY_TOKEN


def _search_query(project: dict[str, Any], with_customers: bool = False) -> str:
    """语义检索的查询串：项目名称 + 目标（可选再加干系人）。

    **目标必须进来**：只拿名称（如「AI陪练」）搜，库里真正相关的记忆写的是
    「陪练时长接入」「人均陪练次数」，名称一个词都撞不上；目标里的
    「完善AI陪练功能」才是语义锚点。

    `with_customers=True` 会把客户名也拼进去，用来捞那些**只提客户、不提业务**的记忆。
    代价是客户重叠的项目之间检索会互相拉，候选池变大 —— 用
    `jev.search_with_customers` 开关控制，默认关。
    """
    parts = [str(project.get("name") or "").strip(),
             str(project.get("goal") or "").strip()]
    if with_customers:
        for customer in project.get("customers") or ():
            text = str(customer or "").strip()
            if text:
                parts.append(text)
    return " ".join(part for part in parts if part) or str(project.get("project_id") or "")


def _safe_search(client: OVClient, user: str, query: str,
                 per_user: int, stats: dict[str, Any] | None = None
                 ) -> list[dict[str, Any]]:
    """单个用户的语义检索；失败当空结果，不让一个用户拖垮整次判定。

    检索是**按 key 的用户维度**走的：用 A 的 key 搜不到 B 的记忆，
    所以必须逐用户检索再合并（管理员 key 全局搜只覆盖他自己的记忆，
    实测与关键词命中集交集仅 1/89）。
    """
    try:
        key = client.user_key(user)
        result = client.search(key, query, limit=per_user)
    except OVError:
        if stats is not None:
            stats["search_failed_users"] = stats.get("search_failed_users", 0) + 1
        return []
    hits = []
    for hit in result.get("hits") or []:
        if str(hit.get("kind") or "") != "memories":
            continue
        uri = str(hit.get("uri") or "")
        if not uri:
            continue
        # 检索结果常常不带 category，得从 URI 路径里取：
        # viking://user/X/memories/<category>/... —— 拿不到的话
        # exclude_categories 会变成静默失效的空过滤。
        if _is_meta_memory(uri):
            continue
        category = str(hit.get("category") or "").strip()
        if not category:
            found = re.search(r"/memories/([^/]+)/", uri)
            category = found.group(1) if found else ""
        if not category:
            # 不在任何类别目录下的文件（profile.md 之类）不是记忆
            continue
        hits.append({"user": user, "uri": uri,
                     "score": float(hit.get("score") or 0),
                     "entry": {"uri": uri, "category": category,
                               "mod_time": hit.get("mod_time") or ""}})
    return hits


def _mention(text: str, tenant: str, tenants: dict[str, list[str]]) -> bool:
    """记忆正文里是否真的出现了这个客户（含别名）。

    中文名直接子串匹配；**ASCII 别名必须走词边界**（`match_alias`）——
    宝胜的别名里有 `ps` 这种两字母串，子串匹配会撞进 `maps`/`steps`/`apis`
    之类的英文单词，批量误报「卡片漏配客户」。
    """
    body = text or ""
    if tenant in body:
        return True
    for alias in tenants.get(tenant, []) or []:
        if not alias:
            continue
        if alias.isascii():
            if match_alias(body, alias):
                return True
        elif alias in body:
            return True
    return False


def _is_meta_memory(uri: str) -> bool:
    """OV 的元数据文件不是记忆，不能当候选。

    实测漏进过项目目录的两类：
      · `memories/profile.md`        用户个人档案（没有类别子目录）
      · `memories/events/**/.<name>.md`  OV 自动生成的目录概览
        （`.overview.md`，`generated_by: MemoryUpdater`）
    它们会被语义检索命中、被判「属于本项目」，然后写进项目目录当记忆。
    """
    base = str(uri or "").rsplit("/", 1)[-1].lower()
    return base.startswith(".") or base == "profile.md"


def _category_excluded(entry: dict[str, Any], excluded: list[str]) -> bool:
    """按类别过滤候选（默认不过滤）。"""
    if not excluded:
        return False
    return str(entry.get("category") or "").strip().lower() in excluded


def collect_candidates(client: OVClient, key: str, project: dict[str, Any],
                       limit: int = JUDGE_LIMIT,
                       per_user: int = SEARCH_PER_USER,
                       min_score: float = 0.0,
                       stats: dict[str, Any] | None = None,
                       exclude_categories: list[str] | None = None,
                       with_customers: bool = False) -> list[dict[str, Any]]:
    """语义检索挑候选：逐用户检索 → 合并去重 → 取 top-N 读正文。

    **不用关键词筛**。字面关键词是硬闸门：没命中就永远进不了 L2，
    而填词靠人工，填错一次就是一批记忆永久沉默（实测同一张卡片，
    按客户名筛出 7 条噪声、按主题词才有 94 条，差 13 倍）。

    语义检索不设扫描上限：每个用户都搜，搜到多少收多少，只在
    「送模型判定的条数」上受 `limit` 限制（那是延迟/成本的取舍，不是召回闸门）。
    """
    query = _search_query(project, with_customers=with_customers)
    hidden = list(exclude_categories or [])
    dropped = 0
    existing = _existing_sources(client, key, project["project_id"])
    try:
        users = [str(u.get("user_id") or u.get("id") or "").strip()
                 for u in client.users()]
    except OVError:
        return []
    users = [user for user in users if user]

    with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as pool_exec:
        batches = list(pool_exec.map(
            lambda user: _safe_search(client, user, query, per_user), users))

    # 去重：同一份记忆可能在多个用户下各有一份副本，按 URI 只留最高分
    best: dict[str, dict[str, Any]] = {}
    for batch in batches:
        for hit in batch:
            uri = hit["uri"]
            if any(pattern.match(uri) for pattern in existing):
                continue
            if _category_excluded(hit.get("entry") or {}, hidden):
                dropped += 1
                continue
            current = best.get(uri)
            if current is None or hit["score"] > current["score"]:
                best[uri] = hit

    ranked = sorted(best.values(), key=lambda hit: hit["score"], reverse=True)
    # 相似度下限：砍掉明显不相关的长尾。**这些记忆没被丢弃**，只是本轮不送模型，
    # 把 search_min_score 调低重跑还能判到。
    above = [hit for hit in ranked if hit["score"] >= min_score]
    if stats is not None:
        stats["matched"] = len(ranked)
        stats["below_threshold"] = len(ranked) - len(above)
        stats["kept"] = min(len(above), limit)
        stats["category_dropped"] = dropped
    # 只返回元数据，**不预读正文**：一次判定可能几百个候选，全读一遍正文
    # 要几分钟（402 条 × 0.5s ≈ 200s），而单轮实际只判得了几十条。
    # 正文改由判定线程按需并发读取。
    return [{"user": hit["user"], "entry": hit["entry"], "score": hit["score"]}
            for hit in above[:limit]]


def _norm_source(uri: str) -> str:
    """来源 URI 正则：隐私占位符当作通配符。

    实测同一个文件，写副本时 API 返回的路径把一段真实文字替换成了
    `{{ov_privacy:...}}`（例如 `starbucks_course_access_{{...}}_diagnosis.md`），
    而 list_memories 返回原文 `starbucks_course_access_missing_diagnosis.md`。
    占位符位置对应的是被脱敏的原文，所以那块只能当 `.*` 匹配，
    直接删掉或字符串比都会漏 —— 漏了就会把已在项目里的记忆重判一遍。
    """
    pieces = [re.escape(part) for part in _PRIVACY_TOKEN.split(uri or "")]
    return ".*".join(pieces) + "$"


def _existing_sources(client: OVClient, key: str, project_id: str) -> list[re.Pattern]:
    """项目里已归集记忆的**来源 URI**。

    **必须按来源去重，不能按文件名**：副本中文化后文件名变成中文，
    再按 `<owner>-<英文标题>.md` 去比就永远对不上，于是已经在项目里的记忆
    会被当成新候选重新判定一遍（浪费调用，还可能把它判到别处去）。
    """
    from src.domain.tenantmem.collector import parse_header

    folder = project_uri(project_id, MEMORY_SUBDIR)
    try:
        nodes = client.list_tree(key, folder)
    except Exception:                                        # noqa: BLE001
        return set()
    patterns: list[re.Pattern] = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("isDir"):
            continue
        # rel_path 有时带 `memory/` 前缀，取基名再拼，否则会整批跳过
        name = str(node.get("rel_path") or node.get("name") or "").strip("/").split("/")[-1]
        if not name.endswith(".md"):
            continue
        try:
            meta = parse_header(client.read_uri(key, f"{folder}/{name}"))
        except Exception:                                    # noqa: BLE001
            continue
        raw = str(meta.get("source") or "").strip()
        if raw:
            try:
                patterns.append(re.compile(_norm_source(raw)))
            except re.error:
                continue
    return patterns
