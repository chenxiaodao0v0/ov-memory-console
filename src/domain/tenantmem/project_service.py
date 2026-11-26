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
    HttpJevProvider, JevError, ProjectOption, decide, labels_from_keywords,
    landing_uri, match_by_keyword, narrow_projects,
)
from concurrent.futures import ThreadPoolExecutor

from src.paths import ROOT

# 单次判定最多扫多少条记忆元数据、送多少条给模型。
# 扫描上限曾是 800，在公司池（8700+ 条、22 个用户）上直接把 86% 的记忆挡在门外，
# 判定只看到前 800 条里的命中（实测全池命中 7 条，800 内只剩 1 条）。
# 元数据扫描很便宜（只读列表不读正文），所以放到足够大，只对**命中项读正文**并限量。
MAX_SCAN = 20000
# 扫描元数据时的并发度：公司 22 个用户串行要 50 多秒，并发后十几秒
SCAN_WORKERS = 6
SCAN_LIMIT = MAX_SCAN          # 兼容旧引用
JUDGE_LIMIT = 20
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
    probability: float = 0.0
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title, "owner": self.owner, "uri": self.uri,
            "stage": self.stage, "project_id": self.project_id,
            "probability": round(self.probability, 3), "decision": self.decision,
            "customers": list(self.customers), "products": list(self.products),
            "labels": list(self.labels),
            "landing_kind": self.landing_kind, "landing_uri": self.landing_uri,
            "narrowed": self.narrowed, "jev_called": self.jev_called,
            "probabilities": {k: round(v, 4) for k, v in self.probabilities},
            "reason": self.reason,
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
        "auto_threshold": float(section.get("auto_threshold") or 0.90),
        "review_threshold": float(section.get("review_threshold") or 0.70),
        "judge_limit": int(section.get("judge_limit") or JUDGE_LIMIT),
        # 元数据扫描上限。公司池 8700+ 条，默认放到足够大；
        # 正文只对命中项读且受 judge_limit 限制，所以这里放宽很便宜。
        "scan_limit": int(section.get("scan_limit") or MAX_SCAN),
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
        "force_review": bool(section.get("force_review", True)),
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


def _needles(project: dict[str, Any]) -> list[str]:
    """廉价预筛关键词：项目名、客户（含英文别名）、产品。

    **别名必须带上**：真实记忆的文件名多为英文 slug（`starbucks_xxx`），
    只按中文「星巴克」预筛会一条都匹配不到，判定按钮直接空转。
    """
    aliases = _tenant_aliases()

    def as_list(value: Any) -> list[str]:
        """列表字段可能是真列表，也可能是卡里的逗号串。

        `list("乐高, 喜茶")` 会拆成单字，needles 变成 `乐`/`高`/`,` 这种，
        几乎任何记忆都命中，预筛直接失效 —— 必须归一化。
        """
        if isinstance(value, str):
            return [piece.strip() for piece in value.split(",") if piece.strip()]
        return [str(piece).strip() for piece in (value or []) if str(piece).strip()]

    out: list[str] = []
    # 配了关键词就只用「名称 + 关键词 + 产品」预筛，**不再用客户**。
    # 客户在 v2 里是标签不是筛选键：一个客户名下可能有多个完全不同的交付，
    # 拿客户筛会把它们全捞进来（实测公司池项目 aitr：按客户筛出的 6 条候选
    # 全是报名/证书/接口分工等无关工作，而真正相关的 94 条陪练记忆一条没进）。
    keywords = as_list(project.get("keywords"))
    scope = ([project.get("name")] + keywords + as_list(project.get("products"))
             if keywords
             else [project.get("name")] + as_list(project.get("customers"))
             + as_list(project.get("products")))
    for value in scope:
        text = str(value or "").strip()
        if not text:
            continue
        for candidate in [text] + aliases.get(text, []):
            if candidate and candidate not in out:
                out.append(candidate)
    return out


def _safe_memories(client: OVClient, user: str) -> list[dict[str, Any]]:
    """单个用户的记忆列表；读失败当空列表，不让一个用户拖垮整次判定。"""
    try:
        return list(client.list_memories(user))
    except OVError:
        return []


def collect_candidates(client: OVClient, key: str, project: dict[str, Any],
                       limit: int = JUDGE_LIMIT,
                       scan_limit: int = MAX_SCAN) -> list[dict[str, Any]]:
    """扫池挑出「可能相关」的记忆。

    分两段做，避免「扫到上限就停」把后半池子的命中全漏掉：

        1. 只读**元数据**（list_memories）扫完所有用户，收集命中项 —— 很便宜
        2. 对命中项按修改时间倒序取前 `limit` 条，**只给这些读正文**

    正文读取贵、元数据便宜，所以上限要加在第 2 段而不是第 1 段。
    以前在扫描循环里 `scanned > 800` 直接 return，公司池 8780 条里
    真实命中 7 条，只有排在 800 以内的 1 条被判定，其余 6 条全丢。
    """
    needles = _needles(project)
    existing = _existing_sources(client, key, project["project_id"])
    try:
        users = [str(u.get("user_id") or u.get("id") or "").strip()
                 for u in client.users()]
    except OVError:
        return []

    matches: list[tuple[str, dict[str, Any]]] = []
    scan_users = [u for u in users if u]
    # 22 个用户串行扫要 50 多秒（公司 OV 在远端），并发后降到十几秒。
    # 扫完再排序，所以并发不影响「按修改时间取最近」的语义。
    with ThreadPoolExecutor(max_workers=SCAN_WORKERS) as pool_exec:
        fetched = list(pool_exec.map(_safe_memories, [client] * len(scan_users), scan_users))

    scanned = 0
    for user, entries in zip(scan_users, fetched):
        for entry in entries:
            scanned += 1
            if scanned > scan_limit:
                break
            uri = str(entry.get("uri") or "")
            if not uri:
                continue
            # 预筛文本要带上 URI：真实记忆的文件名是英文 slug，只查中文名会漏光
            head = " ".join([
                str(entry.get("title") or ""),
                str(entry.get("name") or ""),
                str(entry.get("summary") or ""),
                uri,
            ]).lower()
            if needles and not any(n.lower() in head for n in needles):
                continue
            if any(p.match(uri or "") for p in existing):
                continue
            matches.append((user, entry))
        if scanned > scan_limit:
            break

    # 最近改过的更可能是当前在做的项目内容，优先读它们的正文
    matches.sort(key=lambda pair: str(pair[1].get("mod_time") or ""), reverse=True)

    out: list[dict[str, Any]] = []
    for user, entry in matches[:limit]:
        try:
            body = client.read_content(user, str(entry.get("uri") or ""))
        except OVError:
            continue
        out.append({"user": user, "entry": entry, "body": body})
    return out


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
                               force_review=bool(settings.get("force_review", True)))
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
        decision.decision = verdict.decision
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
    decision.probability = verdict.probability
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
                  limit: int = JUDGE_LIMIT, apply: bool = False) -> JudgeReport:
    """对一个项目跑完整判定；apply=True 时把判给本项目的记忆真正归入。"""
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
    candidates = collect_candidates(client, key, target, limit=limit,
                                scan_limit=int(settings.get("scan_limit") or MAX_SCAN))
    for item in candidates:
        feature = build_feature(item["entry"], item["body"])
        try:
            decision = decide_memory(feature, projects, provider, settings, tenants)
        except JevError as exc:
            report.errors += 1
            report.message = f"判定中断：{exc}"
            break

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

    report.judged = len(candidates)
    report.elapsed_ms = int((time.time() - started) * 1000)
    if not candidates:
        report.message = "没有找到可判定的候选记忆（项目关键词没匹配到任何内容）"
    return report


# ---------------- 写入 ----------------

def _store(client: OVClient, key: str, project_id: str, item: dict[str, Any],
           feature: Any, decision: MemoryDecision) -> bool:
    """写进项目目录。ACL 在项目创建时已设好，新文件自动继承。"""
    uri = f"{project_uri(project_id, MEMORY_SUBDIR)}/{slug_for_memory(item['user'], feature.uri, feature.title)}"
    return _write_memory(client, key, uri, item, feature, decision,
                         tenant="", matched=project_id)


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
