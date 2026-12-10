"""租户记忆 · 语义判定层

把「这条记忆属于哪个项目」交给决策模型（Jev / 本地 Laya sidecar），
再由 `attribution` 决定落点与复核分流。

    provider.py     决策后端的抽象与实现（HTTP / Stub）
    attribution.py  记忆 → state/questions → Verdict
"""

from src.domain.tenantmem.semantic.attribution import (
    AUTO_THRESHOLD, CUSTOMER_NONE, CUSTOMER_QUESTION, L1Hit, LabelEvidence, Labels, NarrowResult,
    MAX_LABELS_CUSTOMER, MAX_LABELS_PRODUCT, NONE_LABEL, PRODUCT_QUESTION,
    PROJECT_QUESTION, REVIEW_THRESHOLD, ProjectOption, build_criteria,
    build_label_map,
    build_state, decide, format_verdict, judge_labels, labels_from_keywords,
    landing_uri, match_by_keyword, narrow_projects, runner_up, verdict_from,
)
from src.domain.tenantmem.semantic.provider import (
    ChoiceOutcome, DecisionProvider, HttpJevProvider, JevError, StubProvider,
    Verdict,
)

__all__ = [
    "AUTO_THRESHOLD", "REVIEW_THRESHOLD", "NONE_LABEL", "PROJECT_QUESTION",
    "CUSTOMER_QUESTION", "PRODUCT_QUESTION", "CUSTOMER_NONE",
    "MAX_LABELS_CUSTOMER", "MAX_LABELS_PRODUCT",
    "ChoiceOutcome", "DecisionProvider", "HttpJevProvider", "JevError",
    "L1Hit", "LabelEvidence", "Labels", "NarrowResult", "ProjectOption", "StubProvider", "Verdict",
    "build_criteria", "build_label_map", "build_state", "decide",
    "format_verdict", "judge_labels",
    "labels_from_keywords", "landing_uri", "match_by_keyword", "narrow_projects",
    "runner_up", "verdict_from",
]
