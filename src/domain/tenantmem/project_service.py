"""项目判定服务：L1 关键词定案 → L2 Jev 语义判定 → 标签兜底 → 落点四象限。

**完整流程（这是设计稿的实现，不是简化版）**

    个人记忆
      ↓ L1 确定性规则：标题含项目名，或同时含「客户名+产品名」 → 直接定案，0 成本
      ↓ L2 Jev 语义：Choice 选项目（项目互斥），criteria = {项目ID: "名称：目标"} + none
      ↓ 阈值分流：≥0.90 auto / 0.70~0.90 review / <0.70 或 none → 走标签
      ↓ 标签判定：Choice 读概率分布取多标签（客户≤3、产品≤2）
      ↓ 落点四象限
            有项目       → projects/<项目>/memory/
            无项目有客户 → projects/_inbox/<客户>/
            无客户有产品 → products/<产品>/memory/
            都没有       → 不归集

**为什么标签用 Choice 不用 Noul**：实测 Noul 对中文专有名词几乎失效
（问「是否涉及安踏」，一条满是安踏的记忆只得 0.118），而 Choice 头很稳
（项目归属 4/4 命中、概率 0.95+）。所以借 Choice 的概率分布做多标签打分。

**为什么 L1 只看标题**：正文提到项目名常是对比或引用，用它定案会重演
关键词法「正文提及 12/12 全误判」的老问题。
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.collector import (
    _write_with_retry, build_header, content_hash, now_stamp, sanitize_title,
)
from src.domain.tenantmem.features import build_feature
from src.domain.tenantmem.projects import (
    MEMORY_SUBDIR, ensure_owned_space, list_projects, project_uri, slug_for_memory,
)
from src.domain.tenantmem.semantic import (
    AUTO_THRESHOLD, REVIEW_THRESHOLD, HttpJevProvider, JevError,
    ProjectOption, decide, labels_from_keywords,
    landing_uri, match_by_keyword, narrow_projects,
)
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeout

from src.domain.tenantmem.rules import match_alias

from src.paths import ROOT

# 送模型判定的条数上限（按相似度取前 N）。这是延迟/成本的取舍，不是召回闸门：
# 候选池由语义检索全量产出，不设扫描上限；超出上限的本次不判，下次调大还能判到。
JUDGE_LIMIT = 150
# 相似度下限：低于它的候选直接不进本轮判定。
# 注意这个是**会少判记忆**的，所以默认值取保守（0.80）并可配置。
# 实测三个项目分数分布不同（中位 0.775~0.818），阈值定太高会误伤整体分数偏低的项目。
SEARCH_MIN_SCORE = 0.80
# 语义检索的并发度（公司 22 个用户串行约 50 秒，并发后十几秒）
SEARCH_WORKERS = 6
# 判定（调模型）的并发度。串行时每条 ~5s，20 条要 100s；并发 8 路降到十几秒。
JUDGE_WORKERS = 8
# 单次 HTTP 请求里最多判多久。超过就返回「还没判完」，前端自动续判。
# 一次判 400 条要几分钟，撑满一个请求会被网关 504 掐断；
# 留够余量给「超时后还在飞的那几个调用」，否则实际耗时 = 预算 + 最慢一个调用。
JUDGE_MAX_SECONDS = 30
# limit<=0（不限）时一次最多取多少候选去判；正常项目远到不了这个数
MAX_CANDIDATES = 5000
# 每个用户检索取多少条。取大一点保证召回，去重排序后再截到 JUDGE_LIMIT。
SEARCH_PER_USER = 50
MAX_PROJECTS = 25
# 送给 Jev 的选项下限：只剩 1 个候选时补对照项（实测二元判断更容易判错）
MIN_OPTIONS = 3

# 标签候选上限：只把记忆里真的出现过的客户/产品送去判定
MAX_CUSTOMER_CANDIDATES = 6


@dataclass
class MemoryDecision:
    """一条记忆的完整判定结果。"""

    title: str
    owner: str
    uri: str
    stage: str = "none"              # l1 | l2 | label | none
    project_id: str = ""
    probability: float = 0.0         # probabilities[选中项]
    confidence: float = 0.0          # 分布集中度，界面与分档都用这个
    decision: str = "inbox"          # auto | review
    customers: tuple[str, ...] = ()
    products: tuple[str, ...] = ()
    labels: tuple[dict[str, str], ...] = ()
    landing_kind: str = "drop"       # project | inbox | product | drop
    landing_uri: str = ""
    narrowed: int = 0                # L1 预筛后剩下几个候选项目
    jev_called: bool = False         # 这条记忆是否真的花了模型调用
    # 模型给每个项目的概率（project_id -> 概率）。界面展示分布、离线调阈值都要用。
    probabilities: tuple[tuple[str, float], ...] = ()
    reason: str = ""
    # 项目内的干系人（客户），多值用「、」连接；空串 = 产品级/通用。
    # 写进副本文件头的 tenant 字段。
    stakeholder: str = ""
    # 记忆里提到、但该项目卡片没配的客户 —— 用来提示管理员补配（漏配检查）
    unlisted: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title, "owner": self.owner, "uri": self.uri,
            "stage": self.stage, "project_id": self.project_id,
            "probability": round(self.probability, 3),
            "confidence": round(self.confidence, 3), "decision": self.decision,
            "customers": list(self.customers), "products": list(self.products),
            "labels": list(self.labels),
            "landing_kind": self.landing_kind, "landing_uri": self.landing_uri,
            "narrowed": self.narrowed, "jev_called": self.jev_called,
            "probabilities": {k: round(v, 4) for k, v in self.probabilities},
            "reason": self.reason, "stakeholder": self.stakeholder,
            "unlisted": list(self.unlisted),
        }


@dataclass
class JudgeReport:
    """一次判定的整体结果，直接给前端渲染。"""

    project_id: str
    judged: int = 0
    to_pull: list[dict[str, Any]] = field(default_factory=list)
    others: list[dict[str, Any]] = field(default_factory=list)
    labelled: list[dict[str, Any]] = field(default_factory=list)
    rejected: int = 0
    errors: int = 0
    by_stage: dict[str, int] = field(default_factory=dict)
    jev_calls: int = 0               # 实际花掉多少次模型调用
    backend: str = ""                # 本次用的判定后端（genllm:model / jev）
    elapsed_ms: int = 0
    wrote: int = 0
    pending: int = 0                 # 本轮因时间预算没判完的条数（前端据此续判）
    filtered: int = 0                # 因低于相似度下限、本轮没送判定的条数
    offset: int = 0                  # 下一轮续判的起始游标（skip 的兜底）
    judged_uris: list[str] = field(default_factory=list)  # 本轮判过的 URI
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "judged": self.judged,
            "to_pull": self.to_pull,
            "others": self.others[:10],
            "labelled": self.labelled[:10],
            "rejected": self.rejected,
            "errors": self.errors,
            "by_stage": self.by_stage,
            "jev_calls": self.jev_calls,
            "backend": self.backend,
            "elapsed_ms": self.elapsed_ms,
            "wrote": self.wrote,
            "pending": self.pending,
            "filtered": self.filtered,
            "offset": self.offset,
            "judged_uris": self.judged_uris,
            "message": self.message,
        }


def jev_settings() -> dict[str, Any]:
    """读 config.json 的 jev 段。缺省时用本地 sidecar 的默认地址。"""
    try:
        raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    except Exception:                                        # noqa: BLE001
        raw = {}
    section = raw.get("jev") if isinstance(raw.get("jev"), dict) else {}
    return {
        "enabled": section.get("enabled", True),
        "base_url": str(section.get("base_url")
                        or os.environ.get("JEV_BASE_URL") or "http://127.0.0.1:8788"),
        "api_key": str(section.get("api_key") or os.environ.get("JEV_API_KEY") or ""),
        "timeout": float(section.get("timeout") or 60),
        # 默认值引用 attribution 里的常量，避免两处各写一套漂移
        "auto_threshold": float(section.get("auto_threshold") or AUTO_THRESHOLD),
        "review_threshold": float(section.get("review_threshold") or REVIEW_THRESHOLD),
        # 送模型判定的条数上限（按相似度取前 N）。0 = 不限。
        # 默认 150：实测每条约 1.5~2.5 秒（8 并发），150 条约 6 分钟。
        "judge_limit": int(section.get("judge_limit", JUDGE_LIMIT)),
        # 相似度下限：低于它的候选本轮不判（会少判记忆，按需调低）
        "search_min_score": float(section.get("search_min_score", SEARCH_MIN_SCORE)),
        # 预筛查询串是否带上干系人（客户）。默认关：
        # 客户重叠的项目会互相拉候选（喜茶同时挂在 payment/signup），
        # 需要按 A/B 结果决定开不开。
        "search_with_customers": bool(section.get("search_with_customers", False)),
        # 不参与判定的记忆类别（默认空 = 全参与）。
        # events / trajectories 是「过程记录」，可复用性低于 cases / experiences；
        # 但实测它们与 cases/experiences 只有约 18% 同主题重复，砍掉会丢真实项目记录。
        # 想省时间再配 ["events","trajectories"]，默认不砍。
        "exclude_categories": [str(c).strip().lower()
                               for c in (section.get("exclude_categories") or [])
                               if str(c).strip()],
        # 单轮判定的时间预算（秒）
        "judge_max_seconds": int(section.get("judge_max_seconds") or JUDGE_MAX_SECONDS),
        "judge_workers": int(section.get("judge_workers") or JUDGE_WORKERS),
        # 每个用户语义检索取多少条（保证召回；最终送判定受 judge_limit 限制）
        "search_per_user": int(section.get("search_per_user") or SEARCH_PER_USER),
        # 项目开始前多少天内的记忆仍算候选（0=严格）。立项前调研多就调大。
        # 默认一年 = 实际不过滤。实测「早于项目开始」不是可靠信号：
        # 真成员可能比记录的 started_at 早两个月。要启用请显式配小值。
        "date_grace_days": int(section.get("date_grace_days", 365)),
        # 租户预筛：默认关闭。实测它把候选缩到 1~2 个再补无关项凑数，
        # 反而让模型更难判断 —— 同一批 29 条用例，关预筛召回 21%（阈值0.7），
        # 开预筛只有 11%；最优 F1 从 0.35 升到 0.57。见 docs/EXPERIMENT-benchmark-20261126.md
        "use_prefilter": bool(section.get("use_prefilter", False)),
        # 判定后端：
        #   genllm（默认）—— 生成式大模型，读全文，本地池 100%、公司池盲测 100%
        #   jev           —— 4B CPU 决策模型；同客户相似项目实测 0/9，已不推荐
        "judge_provider": str(section.get("judge_provider") or "genllm").strip().lower(),
        # 生成式模型置信度饱和（实测全是 0.9~1.0），默认一律标待复核
        # 默认不标「待复核」：模型给出的归属结论直接采用。
        # 原来默认 True，但 review 只是副本头里的一个标记，结果照样落盘 ——
        # 没有人工复核闸门，标了也只是个没人处理的标签，反而误导。
        "force_review": bool(section.get("force_review", False)),
    }


def provider_or_error() -> HttpJevProvider:
    settings = jev_settings()
    if not settings["enabled"]:
        raise JevError("语义判定已关闭（config.json 的 jev.enabled）")
    return HttpJevProvider(settings["base_url"], settings["api_key"],
                           timeout=settings["timeout"])


# ---------------- 候选收集 ----------------

def _tenant_aliases() -> dict[str, list[str]]:
    try:
        raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        table = raw.get("tenant_tenants") or {}
    except Exception:                                        # noqa: BLE001
        return {}
    return {str(k): [str(a) for a in (v or []) if str(a).strip()]
            for k, v in table.items() if str(k).strip()}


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


def _verify_stakeholders(title: str, summary: str, body: str, claimed: str,
                         customers: tuple[str, ...],
                         tenants: dict[str, list[str]]
                         ) -> tuple[str, tuple[str, ...]]:
    """确定一条记忆的干系人：模型挑 + 正文验，标题/摘要命中直接补。

    三条规则：
      1. **模型挑的**必须在正文（标题/摘要/正文任一处）出现，否则丢弃 ——
         实测模型有个坏习惯：不确定时就把该项目的**全部客户**都列出来
         （一条本来没有客户的陪练记忆返回「乐高、喜茶、波司登」）。
      2. **模型没挑、但标题或摘要里出现了客户名** → 直接补上。
         标题/摘要写着客户名是最强信号，模型漏判时不应因此丢掉
         （实测有记忆标题就叫「TeamRD-星巴克待办适配改动回滚」，模型返回空）。
      3. **只在正文深处出现** → 仍要模型挑中才算，避免「顺带提一句」被误标。

    返回 (干系人串，按卡片客户顺序；正文提到但卡片没配的租户元组)。
    """
    strong = f"{title}\n{summary}"
    everything = f"{strong}\n{body}"
    claimed_names = {piece.strip() for piece in
                     str(claimed or "").replace(",", "、").split("、") if piece.strip()}
    keep: list[str] = []
    for name in customers:
        if not name:
            continue
        if name in claimed_names and _mention(everything, name, tenants):
            keep.append(name)
        elif _mention(strong, name, tenants):
            keep.append(name)
    unlisted = tuple(sorted(
        tenant for tenant in tenants
        if tenant not in customers and _mention(everything, tenant, tenants)))
    return "、".join(keep), unlisted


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


_PRIVACY_TOKEN = re.compile(r"\{\{ov_privacy:[^}]*\}\}")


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


# ---------------- 判定编排 ----------------

def decide_memory(feature: Any, projects: list[dict[str, Any]],
                  provider: HttpJevProvider, settings: dict[str, Any],
                  tenants: dict[str, list[str]]) -> MemoryDecision:
    """一条记忆走完整流程：L1 定案 → L1 预筛 → L2 缩候选判定 → 标签落点。

    阶段含义（报告里按这个统计）：
        l1        标题含项目名，直接定案，不调模型
        l2        Jev 在（缩小后的）候选项目里选出结果
        label     判不出项目，但能定位租户/产品，落收件箱或产品空间
        none      什么线索都没有，不归集
    """
    decision = MemoryDecision(
        title=sanitize_title(feature.title), owner=str(feature.user_id or ""),
        uri=feature.uri)
    memory = feature.match_input()
    options = [
        ProjectOption(p["project_id"], p.get("name", ""), p.get("goal", ""),
                      tuple(p.get("customers") or ()), tuple(p.get("products") or ()),
                      str(p.get("started_at") or ""), str(p.get("ended_at") or ""))
        for p in projects[:MAX_PROJECTS]
    ]

    # ---- L1 强定案：标题写了项目名 / 客户+产品词 ----
    hit = match_by_keyword(memory, options)
    if hit is not None:
        decision.stage = "l1"
        decision.project_id = hit.project_id
        decision.probability = 1.0
        decision.decision = "auto"
        decision.reason = hit.matched
        decision.landing_kind = "project"
        decision.landing_uri = project_uri(hit.project_id, MEMORY_SUBDIR)
        return decision

    # ---- 特征：租户 ID / 产品命中 + 记忆日期（供预筛与标签共用）----
    customer_ev, product_ev = labels_from_keywords(
        {"title": feature.title, "summary": feature.summary,
         "text": feature.text, "uri": feature.uri},
        tenants, _all_products(projects))
    customers = tuple(e.label for e in customer_ev)
    products = tuple(e.label for e in product_ev)

    # ---- L1 预筛：缩小候选项目 ----
    if settings.get("use_prefilter"):
        narrowed = narrow_projects(options, customers=customers, products=products,
                                   memory_date=str(memory.get("date") or ""),
                                   grace_days=int(settings.get("date_grace_days") or 0))
        candidates = list(narrowed.candidates)
        narrow_note = narrowed.reason
    else:
        # 不做预筛：所有候选项目一起交给模型。实测比「缩到 1~2 个再补无关项」更准，
        # 4 张卡片整体给模型时它能靠对比判断。
        candidates = list(options)
        narrow_note = f"全量候选 {len(candidates)} 个"
    pad_note = ""

    # 只剩 1 个候选时补对照项目：实测这模型在二元选择下会变保守
    # —— 一个「安踏陪练一期上线复盘」的记忆，候选只有「安踏AI陪练一期」时
    #    它判 none 0.79（错）；补到 3 个选项后判对 0.99。
    # 补对照不增加调用次数（同一次请求多几个 criteria 而已）。
    if len(candidates) == 1 and len(options) > 1:
        chosen_id = candidates[0].project_id
        extras = [p for p in options if p.project_id != chosen_id]
        need = MIN_OPTIONS - len(candidates)
        candidates += extras[:need]
        pad_note = f"；补 {len(candidates) - 1} 个对照项凑 {len(candidates)} 选项"

    decision.narrowed = len(candidates)
    decision.reason = narrow_note + pad_note

    label_kind, label_uri = landing_uri("", customers, products)
    evidence = "、".join(f"{e.label}@{e.field}" for e in (*customer_ev, *product_ev))

    # 预筛后一个候选都没有 → 不浪费模型调用，直接按标签落点
    if not candidates:
        decision.stage = "label" if (customers or products) else "none"
        decision.customers = customers
        decision.products = products
        decision.labels = tuple({"label": e.label, "field": e.field,
                                 "matched": e.matched} for e in (*customer_ev, *product_ev))
        decision.landing_kind = label_kind
        decision.landing_uri = label_uri
        decision.reason = f"{narrow_note}；无对应项目，跳过模型"
        return decision

    # ---- L2：交给判定后端（默认生成式大模型）----
    backend = settings.get("judge_provider") or "genllm"
    if backend == "genllm":
        from src.domain.tenantmem.semantic import genllm

        verdict = genllm.judge(memory, candidates,
                               auto=settings["auto_threshold"],
                               review=settings["review_threshold"],
                               force_review=bool(settings.get("force_review", False)))
        backend_label = "大模型"
    else:
        verdict = decide(memory, candidates, provider,
                         auto=settings["auto_threshold"],
                         review=settings["review_threshold"])
        backend_label = "Jev"
    decision.jev_called = True
    decision.probabilities = verdict.probabilities
    if verdict.landed:
        decision.stage = "l2"
        decision.project_id = verdict.project_id
        decision.probability = verdict.probability
        decision.confidence = verdict.confidence
        decision.decision = verdict.decision
        chosen = next((p for p in projects if p.get("project_id") == decision.project_id), {})
        decision.stakeholder, decision.unlisted = _verify_stakeholders(
            feature.title, feature.summary, feature.text,
            str(getattr(verdict, "stakeholder", "") or ""),
            tuple(chosen.get("customers") or ()), tenants)
        decision.reason = (f"{narrow_note}；{backend_label}判定：{verdict.reason}"
                           if verdict.reason else f"{narrow_note}；{backend_label}选中项目")
        decision.landing_kind = "project"
        decision.landing_uri = project_uri(verdict.project_id, MEMORY_SUBDIR)
        return decision

    # ---- Jev 也没选中 → 标签落点 ----
    decision.stage = "label" if (customers or products) else "none"
    decision.customers = customers
    decision.products = products
    decision.labels = tuple({"label": e.label, "field": e.field, "matched": e.matched}
                            for e in (*customer_ev, *product_ev))
    # 未命中也要记下分数：否则界面上 confidence 显示 0.00，
    # 看起来像「模型完全没表态」，实际可能是 0.43 只差一点没到复核线。
    decision.probability = verdict.probability
    decision.confidence = verdict.confidence
    decision.landing_kind = label_kind
    decision.landing_uri = label_uri
    decision.reason = (f"{narrow_note}；{backend_label}未命中（{verdict.reason or 'none'}）"
                       + (f"；按关键词落点：{evidence}" if evidence else ""))
    return decision


def _all_products(projects: list[dict[str, Any]]) -> list[str]:
    """所有项目里出现过的产品名，作为产品标签的候选词表。"""
    out: list[str] = []
    for project in projects:
        for product in project.get("products") or ():
            if product and product not in out:
                out.append(product)
    return out


def judge_project(client: OVClient, key: str, project_id: str, *,
                  limit: int | None = None, apply: bool = False,
                  offset: int = 0,
                  skip: set[str] | None = None) -> JudgeReport:
    """对一个项目跑完整判定；apply=True 时把判给本项目的记忆真正归入。

    limit=None 时取 config 的 jev.judge_limit（0 = 不限，判完所有候选）。

    `skip` 是**已判过的 URI 集合**（前端续判时回传）。这是续判的正确做法：
    没有它的话每轮都会重新挑同一批 top-N 再判一遍（实测两轮重叠 9/10 条，
    等于把同样的记忆判三十遍，`pending` 永远不降）。
    用 URI 而不是「第几条」做游标，是因为检索排序在轮次之间会轻微漂移，
    按下标会既重复判又跳过记忆。

    `offset` 保留作兜底（前端没回传 skip 时用），apply=True 时归零：
    写进项目的记忆会被 `_existing_sources` 去重，候选池自己会变短。
    单轮受 judge_max_seconds 时间预算约束，没判完的通过 report.pending
    告诉前端还剩多少，由前端分轮续判 —— 一个请求判几百条会被网关 504 掐断。
    """
    report = JudgeReport(project_id=project_id)
    started = time.time()

    projects = list_projects(client, key)
    target = next((p for p in projects if p.get("project_id") == project_id), None)
    if target is None:
        report.message = f"项目不存在：{project_id}"
        return report

    _, admin = client.admin_key()
    settings = jev_settings()
    backend = settings.get("judge_provider") or "genllm"

    # 只体检当前后端：用生成式大模型时不该再因为 Jev sidecar 没起而拒绝服务
    if backend == "genllm":
        from src.domain.tenantmem.semantic import genllm

        ok, detail = genllm.available()
        if not ok:
            report.message = f"判定模型不可用：{detail}"
            report.elapsed_ms = int((time.time() - started) * 1000)
            return report
        provider = None
        report.backend = f"genllm:{detail}"
    else:
        provider = provider_or_error()
        try:
            provider.health()
        except JevError as exc:
            report.message = f"判定服务不可用：{exc}"
            report.elapsed_ms = int((time.time() - started) * 1000)
            return report
        report.backend = "jev"

    tenants = _tenant_aliases()
    workers = max(1, int(settings.get("judge_workers") or JUDGE_WORKERS))
    budget = max(1, int(settings.get("judge_max_seconds") or JUDGE_MAX_SECONDS))
    per_user = int(settings.get("search_per_user") or SEARCH_PER_USER)
    # limit <= 0 表示不限制：候选有多少判多少（靠前端分轮续判，避免单请求超时）
    if limit is None:
        limit = int(settings.get("judge_limit", JUDGE_LIMIT))
    fetch_limit = limit if limit and limit > 0 else MAX_CANDIDATES
    stats: dict[str, Any] = {}
    pool = collect_candidates(
        client, key, target, limit=fetch_limit, per_user=per_user,
        min_score=float(settings.get("search_min_score") or 0), stats=stats)
    # 落盘模式靠去重自己推进（已归入的下一轮不会出现在池子里），游标要归零
    start = 0 if apply else max(0, int(offset or 0))
    if skip and not apply:
        skipped = {str(uri) for uri in skip}
        pool = [item for item in pool
                if str(item["entry"].get("uri") or "") not in skipped]
        start = 0
    candidates = pool[start:]

    def _judge_one(item: dict[str, Any]):
        uri = str(item["entry"].get("uri") or "")
        try:
            body = client.read_content(item["user"], uri)
        except OVError:
            return None
        item["body"] = body
        feature = build_feature(item["entry"], body)
        return item, feature, decide_memory(feature, projects, provider, settings, tenants)

    # 第一步：并发判定（纯计算 + 调模型，不写任何东西）
    judged: list[tuple[Any, Any, Any]] = []
    deadline = time.time() + budget
    # 不用 with：预算用完时不能等还在飞的调用收尾，否则实际耗时 = 预算 + 最慢一个调用，
    # 会顶穿网关超时（浏览器看到的是 HTML 错误页 → 「响应不是 JSON」）。
    pool_exec = ThreadPoolExecutor(max_workers=workers)
    futures = {pool_exec.submit(_judge_one, item): item for item in candidates}
    try:
        for future in as_completed(futures, timeout=max(0.0, deadline - time.time())):
            try:
                result = future.result()
                if result is not None:
                    judged.append(result)
            except JevError as exc:
                report.errors += 1
                report.message = f"判定中断：{exc}"
            except Exception as exc:                         # noqa: BLE001
                report.errors += 1
                report.message = f"判定异常：{type(exc).__name__}"
    except FuturesTimeout:
        pass
    finally:
        for future in futures:
            future.cancel()
        pool_exec.shutdown(wait=False, cancel_futures=True)
    report.pending = max(0, len(candidates) - len(judged))
    report.offset = start + len(judged)
    report.judged_uris = [str(row[0]["entry"].get("uri") or "") for row in judged]

    # 第二步：串行落盘。并发写会撞 ACL 锁（409 resource is busy），必须一条条来
    for item, feature, decision in judged:
        report.by_stage[decision.stage] = report.by_stage.get(decision.stage, 0) + 1
        if decision.jev_called:
            report.jev_calls += 1
        payload = decision.to_dict()
        if decision.landing_kind == "project" and decision.project_id == project_id:
            report.to_pull.append(payload)
            if apply and _store(client, key, project_id, item, feature, decision):
                report.wrote += 1
        elif decision.landing_kind == "project":
            report.others.append(payload)
        elif decision.landing_kind in ("inbox", "product"):
            # 判不出项目但能定位客户/产品：落收件箱或产品空间，等人工归类
            report.labelled.append(payload)
            if apply and _store_to_landing(client, key, admin, item, feature, decision):
                report.wrote += 1
        else:
            report.rejected += 1

    report.judged = len(judged)
    report.filtered = int(stats.get("below_threshold") or 0)
    report.elapsed_ms = int((time.time() - started) * 1000)
    if not candidates:
        report.message = "没有找到可判定的候选记忆（语义检索没有命中任何内容）"
    elif report.pending:
        report.message = (f"本轮判 {report.judged} 条，还有 {report.pending} 条未判"
                          f"（单轮时间预算 {budget} 秒），继续判定即可")
    elif stats.get("below_threshold"):
        report.message = (f"已判 {report.judged} 条；另有 {stats['below_threshold']} 条"
                          f"相似度低于 {settings.get('search_min_score')} 未送判定"
                          f"（调低 search_min_score 可判到）")
    return report


# ---------------- 写入 ----------------

def _store(client: OVClient, key: str, project_id: str, item: dict[str, Any],
           feature: Any, decision: MemoryDecision) -> bool:
    """写进项目目录。ACL 在项目创建时已设好，新文件自动继承。"""
    uri = f"{project_uri(project_id, MEMORY_SUBDIR)}/{slug_for_memory(item['user'], feature.uri, feature.title)}"
    return _write_memory(client, key, uri, item, feature, decision,
                         tenant=str(decision.stakeholder or ""), matched=project_id)


def _store_to_landing(client: OVClient, key: str, admin: str, item: dict[str, Any],
                      feature: Any, decision: MemoryDecision) -> bool:
    """写进收件箱/产品空间。这些空间要现场建目录并收紧 ACL。"""
    if not decision.landing_uri:
        return False
    outcome = ensure_owned_space(client, key, decision.landing_uri, admin)
    if outcome.error:
        return False
    uri = f"{decision.landing_uri}/{slug_for_memory(item['user'], feature.uri, feature.title)}"
    matched = "、".join(decision.customers or decision.products) or "unlabelled"
    return _write_memory(client, key, uri, item, feature, decision,
                         tenant=matched, matched=matched)


def _write_memory(client: OVClient, key: str, uri: str, item: dict[str, Any],
                  feature: Any, decision: MemoryDecision, *, tenant: str,
                  matched: str) -> bool:
    header = build_header(
        owner=item["user"], source=feature.uri, category=feature.category,
        tenant=tenant, matched_alias=matched,
        collected_at=now_stamp(), digest=content_hash(item["body"]),
        # 文件头记下判定来源与置信度：auto 还是待复核，事后能追溯
        matched_in=f"{decision.stage}:{decision.probability:.2f}"
                   f"{'/review' if decision.decision == 'review' else ''}")
    body = f"{header}# {feature.title}\n\n{item['body'][:4000]}\n"
    try:
        _write_with_retry(client, key, uri, body)
        return True
    except OVError:
        return False


__all__ = [
    "JudgeReport", "MemoryDecision", "collect_candidates", "decide_memory",
    "judge_project", "jev_settings", "provider_or_error",
]
