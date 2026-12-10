"""项目判定服务（薄壳，保留旧导入路径）。

**实现已拆到 `judge/` 包**（原 737 行超过单文件 700 行硬约束）：
    judge/models.py       数据结构（MemoryDecision / JudgeReport）
    judge/settings.py     判定参数与后端装配
    judge/search.py       候选检索与预筛
    judge/decide.py       L1 关键词 → L2 模型 → 证据复核
    judge/landing.py      落点与写盘
    judge/orchestrate.py  单项目判定编排

这里只做重导出，让 views / scripts / tests 的既有 import 零改动。
新代码请直接 `from src.domain.tenantmem.judge import ...`。
"""

from __future__ import annotations

from src.domain.tenantmem.judge import (  # noqa: F401
    JUDGE_LIMIT,
    JUDGE_MAX_SECONDS,
    JUDGE_WORKERS,
    JudgeReport,
    MAX_CANDIDATES,
    MAX_CUSTOMER_CANDIDATES,
    MAX_PROJECTS,
    MIN_OPTIONS,
    MemoryDecision,
    SEARCH_MIN_SCORE,
    SEARCH_PER_USER,
    SEARCH_WORKERS,
    _PRIVACY_TOKEN,
    _all_products,
    _category_excluded,
    _existing_sources,
    _is_meta_memory,
    _mention,
    _norm_source,
    _safe_search,
    _search_query,
    _store,
    _store_to_landing,
    _tenant_aliases,
    _verify_stakeholders,
    _write_memory,
    collect_candidates,
    decide_memory,
    jev_settings,
    judge_project,
    provider_or_error,
)
