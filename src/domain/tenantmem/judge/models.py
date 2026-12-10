"""项目判定引擎 · models（自 project_service.py 拆出）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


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
