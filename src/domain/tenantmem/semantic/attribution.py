"""项目归属判定：把一条记忆交给 Jev，得到「属于哪个项目 + 有多确定」。

模型层只做一件事——判定。落点、阈值、降级由这里决定，保持可解释、可配置。

**判定口径**：
    probability ≥ AUTO_THRESHOLD        → auto，自动归集
    REVIEW_THRESHOLD ≤ p < AUTO        → review，归集但标待复核
    p < REVIEW_THRESHOLD 或判 none      → inbox，不落项目

**为什么必须留 review 档**：实测这条引擎在同一条记忆上会给 0.99，也会给 0.52。
0.52 那种不是「错」，是「不确定」。直接丢掉会漏归，直接归集可能错归
（错归 = 记忆进了错的项目目录，而目录带着 ACL，等同泄漏）。所以中间档人工看一眼。

**为什么不用 Noul 打客户/产品标签**：实测 Noul 对中文专有名词判断不稳定
——「这条记忆是否涉及安踏」问一条满是「安踏」的记忆，只给 0.118。
项目归属走 Choice 是可靠的（4/4 命中），所以这一版只做项目归属。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from src.domain.tenantmem.semantic.provider import (
    ChoiceOutcome, DecisionProvider, JevError, Verdict,
)

# 阈值作用在 **confidence（概率分布集中度）** 上，不是选中项概率。
#
# 官方文档对 Choice 的定义：confidence 是从 probabilities 的分布形状算出来的
# —— 概率摊在几个选项上就是低置信，单峰就是高置信。它本身就是「该不该信」的度量，
# 正好对应我们要决策的「自动归集还是转人工」。
#
# 实测（10 个用例，公司端点）：
#     判对组−判错组的均值差     probability +0.039，confidence +0.193（差 5 倍）
#     不该归用例的最大值        probability 0.713（逼近阈值，危险），confidence 0.365
# 所以用 probability 做阈值会把「模型也在犹豫」的分到自动档，直接造成误归。
#
# 标定依据（两轮真实数据，13 条样本）：
#     正确归入的 7 条，confidence 落在 0.405 / 0.417 / 0.417 / 0.405 / 0.405 /
#                                 0.567 / 0.892
#     误判为项目的 2 条，confidence 只有 0.001 / 0.240 —— 明显更低
# 阈值扫描：review 取 0.30~0.40 时「正确归入 7 条、误归 0 条」；
#          取 0.45 时只能归入 2 条，把 5 条对的挡在门外。
# 所以复核线定 0.35（留出余量，仍能挡住 0.240 那条误判）。
AUTO_THRESHOLD = 0.80
REVIEW_THRESHOLD = 0.35

# state 里 summary 的字符上限。
#
# **这是实测出来的硬约束，不是随手拍的数字**：
# laya 用 mmBERT-base，上下文只有 1024 tokens。服务端把 state 截到 732 tokens
# 就不再加了（实测 1200/2400/4000 字都给 732），且 `truncated` 仍报 False
# —— 也就是说超出的部分**静默丢弃**。
#
# 更要命的是「给得多反而判得差」（5 条真实记忆，全部属于同一项目）：
#     100 字 → 4/5      200 字 → 5/5      300 字 → 3/5
#     500 字 → 2/5      800 字 → 3/5      1177 字（全文）→ 3/5
# 「头 60% + 尾 40%」更差（3/5）→ 关键信息集中在**开头**，尾部是排查过程和注意事项，
# 那些「执行脚本」「验证」「禁止…」是通用词，会把 account_type / user_status 这类
# 真信号稀释掉。
STATE_SUMMARY_LIMIT = 200

# 正文摘录上限（只在 summary 缺失时用）
STATE_TEXT_LIMIT = 1200

NONE_LABEL = "none"
NONE_DESCRIPTION = "不属于以上任何项目：其他客户的工作，或与具体项目无关的通用技术问题"

PROJECT_QUESTION = "这条工程记忆属于哪个项目？"


def _unique_label(base: str, used: set[str]) -> str:
    """为 criteria 生成可读且唯一的键。重名时追加序号。"""
    label = base
    index = 2
    while label in used:
        label = f"{base}（{index}）"
        index += 1
    return label


def build_criteria(projects: Sequence[ProjectOption]) -> dict[str, str]:
    """项目列表 → Choice 的 criteria，末尾总是带上 none。

    **键必须用可读名称，不能用项目 ID。** 这是实测出来的最重要的一个坑：

        同一批 4 条记忆（3 个真项目 + 1 条无关）
            criteria 键 = 项目 ID（`sbux-course-fix`）   → 命中 1/4
            criteria 键 = 项目中文名（`星巴克课程数据修复`）→ 命中 4/4
            criteria 键 = `ID|名称`                     → 命中 1/4

    模型是拿**键的文本**去和 state 做匹配的，ID 这种无语义字符串会让它
    在一堆哈希里瞎猜；换成自然语言名称后，中文语义泛化能力立刻正常
    （「销售话术训练的评分算法调优」→ 安踏 0.548 判对，之前只有 0.372 判错）。

    所以对外返回的 choice 是「标签」，调用方必须用 `build_label_map`
    映射回真正的 project_id。
    """
    criteria: dict[str, str] = {}
    used: set[str] = {NONE_LABEL}
    for project in projects:
        if not project.project_id:
            continue
        label = _unique_label((project.name or "").strip() or project.project_id, used)
        used.add(label)
        criteria[label] = project.describe()
    criteria[NONE_LABEL] = NONE_DESCRIPTION
    return criteria


def build_label_map(projects: Sequence[ProjectOption]) -> dict[str, str]:
    """criteria 标签 → project_id。与 `build_criteria` 用同一套去重规则。"""
    mapping: dict[str, str] = {}
    used: set[str] = {NONE_LABEL}
    for project in projects:
        if not project.project_id:
            continue
        label = _unique_label((project.name or "").strip() or project.project_id, used)
        used.add(label)
        mapping[label] = project.project_id
    return mapping


@dataclass(frozen=True)
class ProjectOption:
    """喂给 Choice 的一个候选项目，同时也是 L1 预筛的依据。"""

    project_id: str
    name: str = ""
    goal: str = ""
    # 客户/产品标签：用于缩小候选集（L1 预筛），也用于 criteria 描述
    customers: tuple[str, ...] = ()
    products: tuple[str, ...] = ()
    started_at: str = ""
    ended_at: str = ""

    def describe(self) -> str:
        """拼成 criteria 里的描述。

        **必须把名称和目标都写进来**：实测只写 ID 或一句笼统目标时判定很飘
        （0.35~0.47，落进复核线以下），写成「名称：目标」这种带具体信息的样子才稳（0.95+）。

        注意：**不要再往里加英文别名**。曾以为加 `ANTA` 能提分，对照实验证明
        纯中文 0.504 vs 带锚点 0.344，反而更差；四种写法（含别名/不含）结果完全一致。
        这个模型认的是字面重叠，别名不改变它看到了什么。
        """
        name = self.name.strip()
        goal = self.goal.strip()
        if name and goal:
            return f"{name}：{goal}"
        return name or goal or self.project_id


def build_state(memory: Mapping[str, Any]) -> dict[str, Any]:
    """记忆特征 → 结构化 state。

    **只放 title + summary，别的字段一律不加。** 这不是省事，是实测出来的：

        同一段描述、同一个项目，只改 state 里塞什么：
            title + summary                → 0.986
            + category + date              → 0.436   ← 置信度塌了
            + category + date + body       → 0.502
            只给 body                       → 0.784

    `category`（events/cases/…）和 `date` 这类元数据对这个判定是纯噪声：
    判定本身仍然选对项目，但概率掉到复核线以下，等于白白把本该自动归集的
    记忆推进人工队列。所以宁可少给字段。

    summary 缺失时才退到正文，因为那时没有更好的内容可用。
    """
    state: dict[str, Any] = {}
    title = memory.get("title")
    if isinstance(title, str) and title.strip():
        state["title"] = title.strip()
    summary = memory.get("summary")
    if isinstance(summary, str) and summary.strip():
        state["summary"] = summary.strip()[:STATE_SUMMARY_LIMIT]
    if "summary" not in state:
        # summary 缺失时才退到正文，同样要截断（上下文只有 1024 tokens）
        body = memory.get("text")
        if isinstance(body, str) and body.strip():
            state["summary"] = body.strip()[:STATE_SUMMARY_LIMIT]
    if not state:
        state["summary"] = "（空记忆）"
    return state


def decide(memory: Mapping[str, Any], projects: Sequence[ProjectOption],
           provider: DecisionProvider, *, auto: float = AUTO_THRESHOLD,
           review: float = REVIEW_THRESHOLD) -> Verdict:
    """判定一条记忆的项目归属。

    没有候选项目时直接返回 inbox —— 不值得为「没有选项」去问模型。
    """
    criteria = build_criteria(projects)
    if len(criteria) <= 1:                              # 只剩 none
        return Verdict(reason="没有可归属的项目")

    try:
        outcome: ChoiceOutcome = provider.ask_choice(
            build_state(memory), PROJECT_QUESTION, criteria)
    except JevError as exc:
        # 判定服务不可用：不猜、不硬塞，留给下一轮
        return Verdict(decision="inbox", reason=f"判定服务不可用：{exc}")

    verdict = verdict_from(outcome, auto=auto, review=review)
    # criteria 的键是「项目名称」，要映射回真正的 project_id。
    # **概率分布也要一起映射**：界面上要展示分布、离线要扫阈值，
    # 留一堆中文键在外面，按 project_id 取值永远是 0。
    mapping = build_label_map(projects)
    remapped = tuple(sorted(((mapping.get(label, label), prob)
                             for label, prob in verdict.probabilities),
                            key=lambda kv: -kv[1]))
    if verdict.project_id:
        real_id = mapping.get(verdict.project_id, verdict.project_id)
        verdict = replace(verdict, project_id=real_id, probabilities=remapped)
    else:
        verdict = replace(verdict, probabilities=remapped)
    return verdict


def verdict_from(outcome: ChoiceOutcome, *, auto: float = AUTO_THRESHOLD,
                 review: float = REVIEW_THRESHOLD) -> Verdict:
    """把模型答案翻成落点结论。与网络无关，可单独测。

    **分档用 confidence（分布集中度），不用选中项概率。** 理由见模块顶部阈值注释：
    模型在两个选项之间摇摆时，选中项概率仍可能有 0.7 以上，但 confidence 会掉到 0.3
    —— 后者才真实反映「它也不确定」。
    """
    label = (outcome.choice or "").strip()
    probability = float(outcome.probability or 0.0)
    confidence = float(outcome.confidence or 0.0)
    ranked = outcome.probabilities

    if not label or label == NONE_LABEL:
        return Verdict(project_id="", probability=probability, confidence=confidence,
                       decision="inbox", probabilities=ranked,
                       reason="模型判定不属于任何已有项目")
    if confidence >= auto:
        return Verdict(project_id=label, probability=probability, confidence=confidence,
                       decision="auto", probabilities=ranked)
    if confidence >= review:
        return Verdict(project_id=label, probability=probability, confidence=confidence,
                       decision="review", probabilities=ranked,
                       reason=f"置信度 {confidence:.2f} 偏低，需人工复核")
    return Verdict(project_id="", probability=probability, confidence=confidence,
                   decision="inbox", probabilities=ranked,
                   reason=(f"置信度 {confidence:.2f} 低于复核线 {review:.2f}"
                           f"（选中项概率 {probability:.2f}，但分布分散）"))


# ---------------- L1 预筛：缩小候选集，不抢 Jev 的决定权 ----------------

@dataclass(frozen=True)
class L1Hit:
    """关键词直接命中的结果。0 成本，不调模型。"""

    project_id: str
    matched: str        # 命中了什么（项目名 / 客户+产品组合）


@dataclass(frozen=True)
class NarrowResult:
    """L1 预筛的输出：候选项目 + 为什么剩这些。"""

    candidates: tuple[ProjectOption, ...]
    reason: str
    described: bool = False     # 是否按标签缩小过（False = 没线索，保留全量）


def match_by_keyword(memory: Mapping[str, Any],
                     projects: Sequence[ProjectOption]) -> L1Hit | None:
    """L1 强定案：标题里出现项目名，或同时出现「客户名 + 产品名」。

    **为什么保留这条**：这是最强证据，命中就 0 成本定案，问模型是纯浪费。
    实测标题真的写全项目名时 L1 命中、模型根本没被调用。

    **为什么只看标题**：正文里提到项目名常常只是对比或引用，
    用它定案会重演关键词法「正文提及 12/12 全误判」的老问题。

    **为什么命中多个就放弃**：两个项目都命中说明这条记忆横跨项目，
    确定性规则没有能力裁决，交给 L2。
    """
    title = str(memory.get("title") or "")
    if not title:
        return None
    hits: list[L1Hit] = []
    for project in projects:
        name = (project.name or "").strip()
        if name and name in title:
            hits.append(L1Hit(project.project_id, f"标题含项目名「{name}」"))
            continue
        customers = [c for c in project.customers if c]
        products = [p for p in project.products if p]
        if customers and products:
            hit_c = [c for c in customers if c in title]
            hit_p = [p for p in products if p in title]
            if hit_c and hit_p:
                hits.append(L1Hit(project.project_id,
                                  f"标题同时含「{hit_c[0]}」与「{hit_p[0]}」"))
    if len(hits) == 1:
        return hits[0]
    return None


# 时间窗宽限天数：项目开始前 N 天内的记忆仍算候选（立项前的调研/规划也属于这个项目）
DEFAULT_DATE_GRACE_DAYS = 0


def _shift_date(date_text: str, days: int) -> str:
    """把 YYYY-MM-DD 往前推 days 天。解析失败就原样返回。"""
    if not days:
        return date_text
    from datetime import date, timedelta
    try:
        year, month, day = (int(part) for part in date_text.split("-"))
        return (date(year, month, day) - timedelta(days=days)).isoformat()
    except (ValueError, TypeError):
        return date_text


def _date_before_start(project: ProjectOption, memory_date: str,
                       grace_days: int = DEFAULT_DATE_GRACE_DAYS) -> bool:
    """记忆日期早于项目开始（放宽 grace_days 天）→ 不可能是这个项目的产物。

    **这条规则实测能清掉高置信误判**：一条 2026-11-17 的「Remotion 宣传片」记忆，
    模型给「星巴克课程数据修复」（项目 11-20 开始）0.985 的高分 —— 纯属误判。
    时间窗先把它排掉，模型一次调用都不用花。

    **风险**：立项前的调研/规划记忆会被排除。所以留了 grace_days 可调，
    默认 0（严格）；如果团队习惯把立项前讨论也归入项目，把它调到 15~30。
    """
    started = (project.started_at or "").strip()
    if not started or not memory_date:
        return False
    return memory_date < _shift_date(started, grace_days)


def narrow_projects(projects: Sequence[ProjectOption], *,
                    customers: Sequence[str], products: Sequence[str],
                    memory_date: str = "",
                    grace_days: int = DEFAULT_DATE_GRACE_DAYS) -> NarrowResult:
    """L1 预筛：用「租户 ID/产品命中 + 项目时间窗」把候选项目缩小。

    **为什么缩候选**：实测这个 CPU 多语模型是「字面匹配器」不是「语义理解器」——
    项目描述里写着「销售话术训练、评分算法」，记忆标题就叫「销售话术训练的评分算法调优」，
    它给项目的概率只有 0.372。候选越少，字面越容易对上，它才给得准。

    **为什么没线索时保留全量**：标签没命中不等于无关（项目可能没配标签，
    或者记忆用的是别的说法）。这时候仍然要交给 L2 判，不能因为预筛空转就丢掉。

    **为什么配了标签的项目必须标签命中才算候选**：这正是预筛的意义——
    一条明确写着「福耀」的记忆，不该在「安踏陪练」项目上花一次模型调用。
    没配任何标签的项目则始终保留（它们只能靠语义判定）。
    """
    if not projects:
        return NarrowResult((), "没有项目")

    customer_set = {c for c in customers if c}
    product_set = {p for p in products if p}
    has_clue = bool(customer_set or product_set)

    if not has_clue:
        kept = tuple(p for p in projects
                     if not _date_before_start(p, memory_date, grace_days))
        reason = "无租户/产品线索，全量候选" if kept else "全部项目都在记忆日期之后"
        return NarrowResult(kept, reason, described=False)

    kept: list[ProjectOption] = []
    dropped_by_label = 0
    dropped_by_date = 0
    for project in projects:
        if _date_before_start(project, memory_date, grace_days):
            dropped_by_date += 1
            continue
        project_customers = {c for c in project.customers if c}
        project_products = {p for p in project.products if p}
        # 完全没配标签的项目无法用标签筛，保留给语义判定
        if not project_customers and not project_products:
            kept.append(project)
            continue
        if project_customers & customer_set or project_products & product_set:
            kept.append(project)
        else:
            dropped_by_label += 1

    parts = [f"线索={'、'.join(sorted(customer_set | product_set))}"]
    parts.append(f"保留 {len(kept)}/{len(projects)}")
    if dropped_by_label:
        parts.append(f"标签不符排除 {dropped_by_label}")
    if dropped_by_date:
        parts.append(f"早于项目开始排除 {dropped_by_date}")
    return NarrowResult(tuple(kept), "；".join(parts), described=True)


# ---------------- L2 之后：标签判定 ----------------

MAX_LABELS_CUSTOMER = 3
MAX_LABELS_PRODUCT = 2

CUSTOMER_QUESTION = "这条工程记忆涉及哪个客户？"
PRODUCT_QUESTION = "这条工程记忆属于哪个产品线？"
CUSTOMER_NONE = "none"
CUSTOMER_NONE_DESC = "不涉及以上任何客户"


@dataclass(frozen=True)
class Labels:
    """标签判定结果。"""

    customers: tuple[str, ...] = ()
    products: tuple[str, ...] = ()
    customer_probs: tuple[tuple[str, float], ...] = ()
    product_probs: tuple[tuple[str, float], ...] = ()
    reason: str = ""


def _labels_from_choice(outcome: ChoiceOutcome, threshold: float,
                        limit: int) -> tuple[tuple[str, ...], tuple[tuple[str, float], ...]]:
    """从一个 Choice 的概率分布里取多标签。

    **为什么用 Choice 而不是 Noul**：实测 Noul 对中文专有名词几乎失效
    （问「是否涉及安踏」，一条满是安踏的记忆只得 0.118）；而 Choice 头很稳
    （项目归属 4/4 命中、概率 0.95+）。所以用一次 Choice 拿整条概率分布，
    再按阈值筛多个标签 —— 等于借 Choice 的头做多标签打分。
    """
    picked = tuple(name for name, prob in outcome.probabilities
                   if name != NONE_LABEL and prob >= threshold)[:limit]
    return picked, outcome.probabilities


@dataclass(frozen=True)
class LabelEvidence:
    """一个标签以及它是怎么被认定的。"""

    label: str
    field: str          # title | summary | text | uri
    matched: str        # 命中的具体写法（中文名或别名）


def labels_from_keywords(memory: Mapping[str, Any],
                         customer_aliases: Mapping[str, Sequence[str]],
                         product_names: Sequence[str]) -> tuple[
                             tuple[LabelEvidence, ...], tuple[LabelEvidence, ...]]:
    """用确定性关键词认定客户/产品标签。

    **为什么标签不交给模型**：实测问「这条记忆涉及哪个客户」，对一条标题里明明
    写着「星巴克」的记忆，模型只给 0.545 —— 两个选项各半，等于抛硬币。
    而「名字出现了没有」是**确定的事实**，用关键词就能得出结论，0 成本且可解释。

    收件箱是人工分拣的暂存区，弱证据也可以接受，所以正文命中同样算数
    （记录命中字段，方便人工判断可信度）。

    ASCII 别名必须带词边界：`ps`（宝胜）不加边界会命中 `snapshot`，
    实测就是这么把一条星巴克记忆同时标成宝胜的。
    """
    from src.domain.tenantmem.rules import match_alias

    fields = (("title", str(memory.get("title") or "")),
              ("uri", str(memory.get("uri") or "")),
              ("summary", str(memory.get("summary") or "")),
              ("text", str(memory.get("text") or "")))

    customers: list[LabelEvidence] = []
    for name, aliases in customer_aliases.items():
        found: LabelEvidence | None = None
        for field, text in fields:
            if not text:
                continue
            if name and name in text:
                found = LabelEvidence(name, field, name)
                break
            for alias in aliases:
                if match_alias(text, alias):
                    found = LabelEvidence(name, field, alias)
                    break
            if found:
                break
        if found is not None:
            customers.append(found)
        if len(customers) >= MAX_LABELS_CUSTOMER:
            break

    products: list[LabelEvidence] = []
    for product in product_names:
        if not product:
            continue
        for field, text in fields:
            if product in text:
                products.append(LabelEvidence(product, field, product))
                break
        if len(products) >= MAX_LABELS_PRODUCT:
            break
    return tuple(customers), tuple(products)


def judge_labels(memory: Mapping[str, Any], provider: DecisionProvider, *,
                 customer_options: Sequence[str], product_options: Sequence[str],
                 threshold: float = REVIEW_THRESHOLD) -> Labels:
    """判客户/产品标签。候选为空的那一轴直接跳过，不浪费调用。"""
    customers: tuple[str, ...] = ()
    products: tuple[str, ...] = ()
    c_probs: tuple[tuple[str, float], ...] = ()
    p_probs: tuple[tuple[str, float], ...] = ()
    state = build_state(memory)
    try:
        if customer_options:
            criteria = {name: f"{name}：该客户的业务需求、缺陷或交付"
                        for name in customer_options}
            criteria[CUSTOMER_NONE] = CUSTOMER_NONE_DESC
            outcome = provider.ask_choice(state, CUSTOMER_QUESTION, criteria)
            customers, c_probs = _labels_from_choice(outcome, threshold, MAX_LABELS_CUSTOMER)
        if product_options:
            criteria = {name: f"{name}：该产品线的能力与迭代"
                        for name in product_options}
            criteria[CUSTOMER_NONE] = "不属于以上任何产品线"
            outcome = provider.ask_choice(state, PRODUCT_QUESTION, criteria)
            products, p_probs = _labels_from_choice(outcome, threshold, MAX_LABELS_PRODUCT)
    except JevError as exc:
        return Labels(reason=f"标签判定失败：{exc}")
    return Labels(customers=customers, products=products,
                  customer_probs=c_probs, product_probs=p_probs)


def landing_uri(project_id: str, customers: Sequence[str],
                products: Sequence[str]) -> tuple[str, str]:
    """落点三分类。返回 (落点分类, uri)。

    有项目       → 项目 memory 目录
    无项目有客户 → projects/_inbox/<客户>（客户明确、项目未定，最常见）
    其余         → 不归集（drop）

    **不再有「产品通用知识」落点**（2026-12-07 起）：产品只是标签，
    归不到项目也没有客户时一律不落档 —— 否则 products/<产品>/memory 会变成
    一个没人认领的垃圾场，靠「产品」猜归属反而制造了假归属。
    产品线索仍写进判定结论（decision.products / labels），只是不决定落点。
    """
    from src.domain.tenantmem.projects import (
        MEMORY_SUBDIR, inbox_uri, project_uri,
    )
    if project_id:
        return "project", project_uri(project_id, MEMORY_SUBDIR)
    if customers:
        return "inbox", inbox_uri(customers[0])
    return "drop", ""


def runner_up(outcome: ChoiceOutcome) -> tuple[str, float]:
    """第二可能的选项，用于在卡片上解释「其实它有点像另一个项目」。"""
    for name, value in outcome.probabilities:
        if name != outcome.choice:
            return name, value
    return "", 0.0


def format_verdict(verdict: Verdict) -> str:
    """一行可读结论，给日志和脚本输出用。"""
    if not verdict.landed:
        return f"inbox p={verdict.probability:.2f}（{verdict.reason or '无归属'}）"
    mark = "auto" if verdict.decision == "auto" else "review"
    return f"{verdict.project_id} p={verdict.probability:.2f} [{mark}]"
