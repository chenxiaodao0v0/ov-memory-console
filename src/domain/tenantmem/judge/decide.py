"""项目判定引擎 · decide（自 project_service.py 拆出）。"""

from __future__ import annotations

from typing import Any
from src.domain.tenantmem.collector import sanitize_title
from src.domain.tenantmem.projects import MEMORY_SUBDIR, project_uri
from src.domain.tenantmem.semantic import HttpJevProvider, ProjectOption, decide, labels_from_keywords, landing_uri, match_by_keyword, narrow_projects
from .models import MemoryDecision
from .settings import MAX_PROJECTS, MIN_OPTIONS
from .search import _mention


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


def decide_memory(feature: Any, projects: list[dict[str, Any]],
                  provider: HttpJevProvider, settings: dict[str, Any],
                  tenants: dict[str, list[str]]) -> MemoryDecision:
    """一条记忆走完整流程：L1 定案 → L1 预筛 → L2 缩候选判定 → 标签落点。

    阶段含义（报告里按这个统计）：
        l1        标题含项目名，直接定案，不调模型
        l2        Jev 在（缩小后的）候选项目里选出结果
        label     判不出项目但能定位客户，落收件箱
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
