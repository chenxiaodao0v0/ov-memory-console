"""项目判定引擎（从 project_service.py 拆出）。

对外只暴露这些名字；既有 `from ...project_service import X` 仍然可用。
"""

from .models import (  # noqa: F401
    JudgeReport, MemoryDecision,
)
from .settings import (  # noqa: F401
    JUDGE_LIMIT, JUDGE_MAX_SECONDS, JUDGE_WORKERS, MAX_CANDIDATES, MAX_CUSTOMER_CANDIDATES, MAX_PROJECTS, MIN_OPTIONS, SEARCH_MIN_SCORE, SEARCH_PER_USER, SEARCH_WORKERS, _PRIVACY_TOKEN, _tenant_aliases, jev_settings, provider_or_error,
)
from .search import (  # noqa: F401
    _category_excluded, _existing_sources, _is_meta_memory, _mention, _norm_source, _safe_search, _search_query, collect_candidates,
)
from .decide import (  # noqa: F401
    _all_products, _verify_stakeholders, decide_memory,
)
from .landing import (  # noqa: F401
    _store, _store_to_landing, _write_memory,
)
from .orchestrate import (  # noqa: F401
    judge_project,
)

__all__ = [
    "JUDGE_LIMIT",
    "JUDGE_MAX_SECONDS",
    "JUDGE_WORKERS",
    "JudgeReport",
    "MAX_CANDIDATES",
    "MAX_CUSTOMER_CANDIDATES",
    "MAX_PROJECTS",
    "MIN_OPTIONS",
    "MemoryDecision",
    "SEARCH_MIN_SCORE",
    "SEARCH_PER_USER",
    "SEARCH_WORKERS",
    "_PRIVACY_TOKEN",
    "_all_products",
    "_category_excluded",
    "_existing_sources",
    "_is_meta_memory",
    "_mention",
    "_norm_source",
    "_safe_search",
    "_search_query",
    "_store",
    "_store_to_landing",
    "_tenant_aliases",
    "_verify_stakeholders",
    "_write_memory",
    "collect_candidates",
    "decide_memory",
    "jev_settings",
    "judge_project",
    "provider_or_error",
]
