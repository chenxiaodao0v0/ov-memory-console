"""项目判定引擎 · settings（自 project_service.py 拆出）。"""

from __future__ import annotations

from typing import Any
import json
import os
import re
from src.domain.tenantmem.semantic import AUTO_THRESHOLD, HttpJevProvider, JevError, REVIEW_THRESHOLD
from src.paths import ROOT


# ---------- 判定参数 ----------

JUDGE_LIMIT = 150

SEARCH_MIN_SCORE = 0.80

SEARCH_WORKERS = 6

JUDGE_WORKERS = 8

JUDGE_MAX_SECONDS = 30

MAX_CANDIDATES = 5000

SEARCH_PER_USER = 50

MAX_PROJECTS = 25

MIN_OPTIONS = 3

MAX_CUSTOMER_CANDIDATES = 6

_PRIVACY_TOKEN = re.compile(r"\{\{ov_privacy:[^}]*\}\}")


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


def _tenant_aliases() -> dict[str, list[str]]:
    try:
        raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        table = raw.get("tenant_tenants") or {}
    except Exception:                                        # noqa: BLE001
        return {}
    return {str(k): [str(a) for a in (v or []) if str(a).strip()]
            for k, v in table.items() if str(k).strip()}
