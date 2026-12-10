"""语义判定 provider：把「这条记忆属于哪个项目」交给决策模型。

**为什么要有抽象层**：官方 TypeSafe Jev 和本地的 Laya sidecar 接口同形
（`state` + `questions` → `answers`），但部署地址、认证、可用模型都不同。
上层只认 `DecisionProvider`，换后端改配置即可。

**字段口径（实测踩过，务必按这个取）**：
    choice 答案里 `confidence` **不是**选中项概率。
    实测同一条记忆 `choice=anta`、`confidence=0.061`、`answer_confidence=0.99`。
    所以统一用 `answer_confidence`，缺失时退回 `max(probabilities)`。
    用 `confidence` 设阈值会把高置信结果全打成「待复核」。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence


# 公司网关（new-api）**强制要求**请求体带 model，缺了就返回
#   400 "请求体缺少有效的 model 字段"
# 本地 sidecar 不校验，所以这个问题在本地测不出来。
# 默认值取公司端点的模型名；换部署时用 config 的 jev.model 覆盖。
DEFAULT_MODEL = "laya-multilingual"


class JevError(RuntimeError):
    """provider 调用失败。上层据此降级，不要当匹配结果处理。"""


@dataclass(frozen=True)
class ChoiceOutcome:
    """一次 Choice 问句的结果。

    **`probability` 和 `confidence` 是两件事**（官方文档明确区分）：
        probability = probabilities[选中项]，即「这条有多可能属于它」
        confidence  = 由**概率分布的集中程度**算出，即「模型对自己的判断有多确定」

    实测这两者对「判对/判错」的判别力差 5 倍：
        判对组−判错组的均值差   probability +0.039，confidence +0.193
        不该归的用例的最大值     probability 0.713（逼近阈值，危险），confidence 0.365（安全）

    所以做「自动归集 vs 人工复核」的阈值，必须用 `confidence`。
    用 probability 会让模型在犹豫时（分布平坦）仍给出高值，直接造成误归。
    """

    choice: str
    probability: float                                  # probabilities[选中项]
    probabilities: tuple[tuple[str, float], ...] = ()    # 全部选项概率，降序
    confidence: float = 0.0                             # 分布集中度（官方口径）

    def probability_of(self, label: str) -> float:
        for name, value in self.probabilities:
            if name == label:
                return value
        return 0.0


@dataclass(frozen=True)
class Verdict:
    """一条记忆的归属结论。"""

    project_id: str = ""                                # 空串表示没有归属
    probability: float = 0.0                            # probabilities[选中项]
    confidence: float = 0.0                             # 分布集中度（分档依据）
    decision: str = "inbox"                             # auto / review / inbox
    probabilities: tuple[tuple[str, float], ...] = ()
    reason: str = ""
    # 项目内的干系人（客户）。空串表示「产品级/通用」，不属于任何单一客户。
    # 目前只有生成式大模型会给出；Jev 后端不产出这项。
    stakeholder: str = ""

    @property
    def landed(self) -> bool:
        """是否有明确的落点。review 也落，但要标记待复核。"""
        return bool(self.project_id) and self.decision in ("auto", "review")


class DecisionProvider(Protocol):
    """决策后端。只暴露我们真正用到的两件事。"""

    name: str

    def ask_choice(self, state: Any, instructions: str,
                   criteria: Mapping[str, str]) -> ChoiceOutcome: ...

    def ask_noul(self, state: Any, instructions: str) -> float: ...


def _parse_choice(answer: Mapping[str, Any]) -> ChoiceOutcome:
    """解析 Choice 答案，把「选中项概率」和「分布集中度」分开取。

    字段来源（实测公司端点 laya-multilingual 同时返回三个）：
        confidence        ← 官方定义：由 probabilities 的集中程度算出（主用这个）
        answer_confidence ← = probabilities[choice]
        x_jev_confidence  ← 介于两者之间，来源不明

    若服务端不返回 confidence（只有 probability），就退回用 probability 当 confidence：
    至少不会因为缺字段把结果全部判成低置信。
    """
    probabilities = answer.get("probabilities") or {}
    pairs = tuple(sorted(((str(k), float(v if isinstance(v, (int, float)) else 0))
                          for k, v in probabilities.items()), key=lambda kv: -kv[1]))
    choice = str(answer.get("choice") or "")

    probability = answer.get("answer_confidence")
    if not isinstance(probability, (int, float)):
        probability = next((v for k, v in pairs if k == choice),
                           pairs[0][1] if pairs else 0.0)

    confidence = answer.get("confidence")
    if not isinstance(confidence, (int, float)):
        # 服务端没有这个字段时退回 probability，避免全被判成低置信
        confidence = probability

    return ChoiceOutcome(choice=choice, probability=float(probability),
                         probabilities=pairs, confidence=float(confidence))


class HttpJevProvider:
    """走 HTTP 调用 Jev（官方或本地 sidecar 都适用）。

    用 urllib 而不是引三方库：控制台不装新依赖，且这一层足够薄。
    """

    name = "jev-http"

    def __init__(self, base_url: str, api_key: str = "", model: str = "",
                 timeout: float = 30.0) -> None:
        if not base_url.strip():
            raise JevError("缺少 Jev 服务地址")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.timeout = timeout

    # ---------- 底层 ----------

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            f"{self.base_url}/v1/systemone", data=body, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read(300).decode("utf-8", "ignore")
            raise JevError(f"Jev 返回 {exc.code}：{detail}") from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise JevError(f"连不上 Jev：{type(exc).__name__} {exc}") from exc

    def _ask(self, state: Any, questions: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {"state": state, "questions": questions,
                                   "model": self.model or DEFAULT_MODEL}
        data = self._post(payload)
        answers = data.get("answers")
        if not isinstance(answers, dict) or not answers:
            raise JevError(f"Jev 没返回 answers：{str(data)[:160]}")
        name = next(iter(questions))
        answer = answers.get(name)
        if not isinstance(answer, dict):
            raise JevError(f"Jev 缺少问题 {name} 的答案")
        return answer

    # ---------- 对外 ----------

    def ask_choice(self, state: Any, instructions: str,
                   criteria: Mapping[str, str]) -> ChoiceOutcome:
        if not criteria:
            raise JevError("Choice 至少要有一个选项")
        answer = self._ask(state, {"choice": {
            "type": "choice", "instructions": instructions,
            "criteria": dict(criteria)}})
        outcome = _parse_choice(answer)
        if not outcome.choice:
            raise JevError(f"Choice 答案缺少 choice 字段：{str(answer)[:160]}")
        return outcome

    def ask_noul(self, state: Any, instructions: str) -> float:
        answer = self._ask(state, {"noul": {
            "type": "noul", "instructions": instructions}})
        value = answer.get("noul")
        if not isinstance(value, (int, float)):
            raise JevError(f"noul 答案缺少 noul 字段：{str(answer)[:160]}")
        return float(value)

    def health(self) -> dict[str, Any]:
        try:
            with urllib.request.urlopen(f"{self.base_url}/health", timeout=5) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:                            # noqa: BLE001
            raise JevError(f"健康检查失败：{type(exc).__name__} {exc}") from exc


class StubProvider:
    """测试用假实现：按给定规则返回，不发网络请求。

    有了它，判定逻辑和阈值分流可以完全离线单测 —— 这是保持
    「匹配可测、可复现」这条边界的关键。
    """

    name = "stub"

    def __init__(self, choices: Mapping[str, Any] | None = None,
                 nouls: Mapping[str, float] | None = None,
                 fail: bool = False) -> None:
        self._choices = dict(choices or {})
        self._nouls = dict(nouls or {})
        self._fail = fail
        self.calls: list[dict[str, Any]] = []

    def ask_choice(self, state: Any, instructions: str,
                   criteria: Mapping[str, str]) -> ChoiceOutcome:
        if self._fail:
            raise JevError("stub 故意失败")
        self.calls.append({"kind": "choice", "state": state, "criteria": dict(criteria)})
        # 未预设时返回 criteria 的第一个选项，方便跑通链路
        default = next(iter(criteria), "")
        value = self._choices.get(_key(state), self._choices.get("*", default))
        if isinstance(value, ChoiceOutcome):
            return value
        if isinstance(value, tuple):
            label, probability = value
        else:
            label, probability = str(value), 0.5
        probabilities = tuple(sorted(
            ((name, probability if name == label else (1 - probability) / max(len(criteria) - 1, 1))
             for name in criteria), key=lambda kv: -kv[1]))
        # 默认让 confidence 跟 probability 一致（模拟「服务端只返回选中项概率」的情形）；
        # 要测「分布平坦」的场景，就把 ChoiceOutcome 直接传进 _choices 里。
        return ChoiceOutcome(choice=label, probability=probability,
                             probabilities=probabilities, confidence=probability)

    def ask_noul(self, state: Any, instructions: str) -> float:
        if self._fail:
            raise JevError("stub 故意失败")
        self.calls.append({"kind": "noul", "state": state})
        return float(self._nouls.get(_key(state), self._nouls.get("*", 0.5)))


def _key(state: Any) -> str:
    """把 state 压成一个键，供 StubProvider 命中预设。"""
    if isinstance(state, dict):
        for name in ("title", "summary", "name"):
            value = state.get(name)
            if isinstance(value, str) and value:
                return value
        return json.dumps(state, ensure_ascii=False, sort_keys=True)[:120]
    return str(state)[:120]


__all__ = [
    "DEFAULT_MODEL", "ChoiceOutcome", "DecisionProvider",
    "HttpJevProvider", "JevError",
    "StubProvider", "Verdict",
]
