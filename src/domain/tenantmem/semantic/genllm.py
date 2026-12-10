"""生成式大模型判定器：读完整条记忆，判断属于哪个项目。

**为什么换成它**（证据见 docs/EXPERIMENT-benchmark-20261126.md）：

| 后端 | 本地池命中 | 公司池盲测命中 | 同客户相似项目 |
|---|---|---|---|
| 生成式大模型 | 100% (19/19) | 100% (20/20) | ✓ 9/9 |
| Jev Choice | 42% | — | ✗ 0/9 |
| Jev Noul | — | — | ✗ 饱和 |

Jev 是 4B CPU 决策模型，做的是主题级模糊匹配：跨客户分得清，同客户两次相似交付
完全分不开（星巴克空值字段 vs 通关状态 0/9）。而「一个客户多个项目」正是 v2 的常态。

**已知限制**：置信度饱和（实测 29 条全在 0.9~1.0），不能拿来做自动/复核分流，
`force_review` 默认关闭：模型给出结论即采用。开着的话结果只多一个 review 标记，
   仍然会落盘 —— 没有人工复核闸门时，标「待复核」只是没人处理的标签。

走控制台已有的 `compose.vlm_settings()` 通道，不引入新依赖。
"""

from __future__ import annotations

import json
import re
import threading
from typing import Any, Mapping, Sequence

from src.domain.compose import _chat, vlm_settings
from src.domain.tenantmem.semantic.provider import Verdict

# 送进模型的正文上限。实测全文和标题+摘要都拿到 100%，取全文更稳，但要控成本。
BODY_LIMIT = 4000
# 全局模型调用闸门：多个人（或多个标签页）同时点判定时，各自 8 路并发会叠加成
# 16、24 路，把模型端点拖慢到单请求几十秒，进而撞上网关超时（现象是「响应不是 JSON」）。
# 用进程级信号量把**总**在飞请求压住，并发只在请求之间分配，不叠加放大。
LLM_CONCURRENCY = 8
_LLM_GATE = threading.BoundedSemaphore(LLM_CONCURRENCY)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)

SYSTEM = """你是工程记忆归档助手。任务：判断一条工作记忆属于哪个项目。

「项目」是团队的一次具体交付或一条明确的工作方向。同一个客户名下可能同时有多个项目，
必须靠记忆里的**具体技术内容**区分，不能只看客户名。

规则：
1. 只能从给定项目里选，或判 none（确实不属于任何一项时）
2. 选中项目后，判断这条记忆涉及该项目下的哪些**干系人（客户）**：
   - 只能在所选项目的「干系人（客户）」列表里选，可以选多个
   - 记忆属于产品级/通用工作、没有指向具体客户时，返回空数组 []
   - 判 none 时也返回空数组
3. confidence 取 0~1，反映你的把握
4. 只输出 JSON，不要额外文字：
   {"project_id": "...", "stakeholders": [], "confidence": 0.0, "reason": "不超过30字"}
"""


def _describe(exc: BaseException) -> str:
    """错误要说人话：OVError 带的是可读原因（HTTP 状态、缺配置），别只留类名。"""
    message = str(getattr(exc, "message", "") or exc).strip()
    return message or type(exc).__name__


def _missing_model_env(settings: Mapping[str, Any]) -> list[str]:
    """还缺哪些模型配置（用环境变量名说，运维一眼能对上）。"""
    return [name for name, key in (("OV_VLM_API_BASE", "api_base"),
                                   ("OV_VLM_API_KEY", "api_key"),
                                   ("OV_VLM_MODEL", "model"))
            if not settings.get(key)]


def available() -> tuple[bool, str]:
    """模型通道是否可用。返回 (ok, 原因)。"""
    try:
        settings = vlm_settings()
    except Exception as exc:                                 # noqa: BLE001
        return False, f"读取模型配置失败：{type(exc).__name__}"
    if not settings.get("api_key"):
        return False, "缺少模型 api_key（vlm_settings 未配置）"
    if not settings.get("api_base") or not settings.get("model"):
        return False, "模型通道缺少 api_base 或 model"
    return True, str(settings.get("model") or "")


def _cards_block(projects: Sequence[Any]) -> str:
    """项目卡片 → 结构化提示词。

    只用「名称 + 项目依据」也能判得不错；把**干系人（客户）/ 产品 / 周期**也写进来，
    是为了让模型顺带判出「属于该项目下哪个干系人」，以及在客户重叠时能靠
    "别的项目挂哪些客户" 做对比。
    """
    lines = []
    for project in projects:
        pid = getattr(project, "project_id", "") or ""
        if not pid:
            continue
        name = (getattr(project, "name", "") or "").strip()
        goal = (getattr(project, "goal", "") or "").strip()
        customers = tuple(getattr(project, "customers", ()) or ())
        products = tuple(getattr(project, "products", ()) or ())
        started = str(getattr(project, "started_at", "") or "").strip()
        ended = str(getattr(project, "ended_at", "") or "").strip()

        block = [f"- id: {pid}", f"  名称：{name or pid}",
                 f"  项目依据：{goal or '（未填写）'}"]
        if customers:
            block.append(f"  干系人（客户）：{'、'.join(customers)}")
        if products:
            block.append(f"  产品：{'、'.join(products)}")
        if started:
            block.append(f"  周期：{started} ~ {ended or '进行中'}")
        lines.append("\n".join(block))
    lines.append("- id: none\n  名称：不属于以上任何一项")
    return "\n".join(lines)


def _prompt(memory: Mapping[str, Any], projects: Sequence[Any]) -> str:
    title = str(memory.get("title") or "").strip()
    summary = str(memory.get("summary") or "").strip()
    body = re.sub(r"\s+", " ", str(memory.get("text") or ""))[:BODY_LIMIT]
    parts = [f"【候选项目】\n{_cards_block(projects)}",
             f"【待判定记忆】\n标题：{title}"]
    if summary:
        parts.append(f"摘要：{summary}")
    if body:
        parts.append(f"正文：\n{body}")
    parts.append("请输出 JSON。")
    return "\n\n".join(parts)


def _parse(reply: str, valid_ids: set[str]) -> tuple[str, float, str, list[str]] | None:
    raw = (reply or "").strip()
    fenced = _FENCE.search(raw)
    if fenced:
        raw = fenced.group(1)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    pid = str(data.get("project_id") or "").strip()
    if pid not in valid_ids:
        return None
    try:
        confidence = float(data.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    reason = str(data.get("reason") or "").strip()[:60]
    raw = data.get("stakeholders")
    if isinstance(raw, str):
        raw = [piece for piece in re.split(r"[,，、\s]+", raw) if piece]
    stakeholders = [str(piece).strip()[:30] for piece in (raw or []) if str(piece).strip()]
    return pid, max(0.0, min(1.0, confidence)), reason, stakeholders[:5]


def judge(memory: Mapping[str, Any], projects: Sequence[Any], *,
          auto: float = 0.90, review: float = 0.70,
          force_review: bool = True,
          settings: dict[str, Any] | None = None) -> Verdict:
    """调大模型判归属。失败时返回 inbox，不猜。"""
    usable = [p for p in projects if getattr(p, "project_id", "")]
    if not usable:
        return Verdict(decision="inbox", reason="没有可归属的项目")

    valid_ids = {p.project_id for p in usable} | {"none"}
    model_settings = settings if settings is not None else vlm_settings()
    missing = _missing_model_env(model_settings)
    if missing:
        # 容器里既没有 ov.conf 也没传环境变量时就是这里：直接说清缺什么
        return Verdict(decision="inbox",
                       reason="模型通道未配置：缺少 " + "、".join(missing))
    try:
        with _LLM_GATE:
            reply = _chat([{"role": "system", "content": SYSTEM},
                           {"role": "user", "content": _prompt(memory, usable)}],
                          model_settings, timeout=110,
                          attempts=2, total_budget=150)
    except Exception as exc:                                 # noqa: BLE001
        return Verdict(decision="inbox", reason=f"大模型调用失败：{_describe(exc)}")

    parsed = _parse(reply, valid_ids)
    if parsed is None:
        return Verdict(decision="inbox", reason="大模型返回无法解析")

    project_id, confidence, reason, raw_stakeholders = parsed
    if project_id == "none":
        return Verdict(project_id="", probability=confidence, confidence=confidence,
                       decision="inbox",
                       reason=reason or "大模型判定不属于任何项目")

    # 置信度饱和 → 默认一律待复核，不因分数高就自动归集
    decision = "review" if force_review else (
        "auto" if confidence >= auto else ("review" if confidence >= review else "inbox"))
    if decision == "inbox":
        return Verdict(project_id="", probability=confidence, confidence=confidence,
                       decision="inbox",
                       reason=reason or f"置信度 {confidence:.2f} 过低")
    # 干系人只认**所选项目的客户列表**：模型瞎填的、写「通用」的一律丢掉。
    # 支持多值 —— 一条记忆同时涉及两个客户时两个都记。
    chosen = next((p for p in usable if p.project_id == project_id), None)
    allowed = tuple(getattr(chosen, "customers", ()) or ())
    picked: list[str] = []
    for raw in raw_stakeholders:
        text = raw.strip()
        if not text or text in ("通用", "产品级", "无", "none"):
            continue
        hit = next((c for c in allowed if c == text), "")
        if not hit:
            hit = next((c for c in allowed if c and (c in text or text in c)), "")
        if hit and hit not in picked:
            picked.append(hit)
    return Verdict(project_id=project_id, probability=confidence, confidence=confidence,
                   decision=decision, reason=reason or "大模型判定命中项目",
                   stakeholder="、".join(picked))


__all__ = ["BODY_LIMIT", "LLM_CONCURRENCY", "SYSTEM", "available", "judge"]

MILESTONE_SYSTEM = """你是项目复盘助手。任务：从项目记忆时间线里提炼「关键里程碑」，并写清来龙去脉。

里程碑是：决策、结论、交付节点、口径确定、方案定稿、故障定界。
不是：做了某件活、开了个会、普通进展、写了一份文档、敲定了某个细节。

每条除了标题和一句话结论，还要写成结构化的一条「小复盘」：
  · background 背景：当时要解决什么问题 / 为什么做（不超过 80 字）
  · actions    关键动作：2~4 条，每条不超过 40 字，写做了什么、怎么做的
  · result     结论与交付：最后定了什么、交付了什么（不超过 80 字）
  · impact     影响与遗留：对后续的影响或还没解决的事（不超过 60 字，没有就填空串）

硬性要求：
1. 每条必须有日期，取该里程碑相关记忆里最早的事件日期，格式 YYYY-MM-DD
2. 每条必须给出 evidence：时间线清单里的编号数组（1~3 个），编号必须真实存在
3. 条目数量由内容决定，**不设上限**；宁可少而准，不要凑数
4. title 不超过 20 字（是「里程碑名」，不是事情全称）；summary 不超过 60 字（一句话结论）
5. background / result 尽量别空；只写给定材料里有的东西，不要编造
6. 材料不足以支撑任何里程碑时，输出 []
7. 只输出 JSON 数组，不要任何额外文字：
   [{"date":"2026-11-24","title":"方案定稿","summary":"一句话结论",
     "background":"解决什么问题","actions":["做了什么","怎么做的"],
     "result":"最终结论","impact":"后续影响","evidence":[3,7]}]
"""

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _milestone_reply(reply: str) -> list[dict[str, Any]] | None:
    """从模型回复里抠出 JSON 数组（容忍 ```json 围栏与前后废话）。"""
    raw = (reply or "").strip()
    raw = re.sub(r"^```\w*\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("["), raw.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, list) else None


def extract_milestones(project: Mapping[str, Any],
                       timeline: Sequence[Mapping[str, Any]],
                       settings: Mapping[str, Any] | None = None
                       ) -> tuple[list[dict[str, Any]], int, str]:
    """时间线 → 里程碑。返回 (milestones, dropped, error)。

    模型只负责挑和概括；**编号校验在代码里做** —— evidence 指向不存在的编号
    说明模型在编，整条丢弃。这是唯一防得住幻觉的手段。
    """
    if not timeline:
        return [], 0, "项目里还没有记忆，无法提炼"
    model_settings = settings if settings is not None else vlm_settings()
    missing = _missing_model_env(model_settings)
    if missing:
        # 容器里既没有 ov.conf 也没传环境变量时就是这里：直接说清缺什么
        return [], 0, ("模型通道未配置：缺少 " + "、".join(missing)
                       + "（容器部署需通过环境变量注入）")
    lines = []
    for item in timeline:
        lines.append(
            f"{item['index']}. {item['date'] or '日期未知'} "
            f"[{item.get('category') or '未分类'}] {item.get('title') or ''}"
            + (f"：{item['summary']}" if item.get("summary") else ""))
    prompt = "\n".join([
        "【项目】" + str(project.get("name") or project.get("project_id") or ""),
        "【目标】" + (str(project.get("goal") or "") or "（未填写）"),
        "【干系人】" + ("、".join(project.get("customers") or ()) or "（未配置）"),
        "【时间线】",
        *lines,
    ])
    try:
        with _LLM_GATE:
            reply = _chat([{"role": "system", "content": MILESTONE_SYSTEM},
                           {"role": "user", "content": prompt}],
                          model_settings, timeout=150,
                          attempts=2, total_budget=240)
    except Exception as exc:                                 # noqa: BLE001
        return [], 0, f"大模型调用失败：{_describe(exc)}"

    data = _milestone_reply(reply)
    if data is None:
        return [], 0, "大模型返回无法解析为 JSON 数组"

    by_index = {int(item["index"]): item for item in timeline}
    milestones: list[dict[str, Any]] = []
    dropped = 0
    seen: set[tuple[str, str]] = set()
    for row in data:
        if not isinstance(row, dict):
            dropped += 1
            continue
        date = str(row.get("date") or "").strip()
        title = str(row.get("title") or "").strip()[:40]
        summary = str(row.get("summary") or "").strip()[:200]
        evidence = row.get("evidence")
        indices: list[int] = []
        for piece in (evidence if isinstance(evidence, list) else []):
            try:
                value = int(piece)
            except (TypeError, ValueError):
                continue
            if value in by_index and value not in indices:
                indices.append(value)
        # 没日期 / 没标题 / 证据编号全对不上 → 丢弃（模型在编）
        if not _ISO_DATE.match(date) or not title or not indices:
            dropped += 1
            continue
        key = (date, title)
        if key in seen:
            dropped += 1
            continue
        seen.add(key)
        detail: dict[str, Any] = {}
        background = str(row.get("background") or "").strip()[:160]
        result_text = str(row.get("result") or "").strip()[:160]
        impact = str(row.get("impact") or "").strip()[:120]
        raw_actions = row.get("actions")
        actions: list[str] = []
        for piece in (raw_actions if isinstance(raw_actions, list) else []):
            text = str(piece).strip()[:80]
            if text and text not in actions:
                actions.append(text)
        if background:
            detail["background"] = background
        if actions:
            detail["actions"] = actions[:6]
        if result_text:
            detail["result"] = result_text
        if impact:
            detail["impact"] = impact
        milestones.append({
            "date": date, "title": title, "summary": summary,
            "detail": detail,
            "evidence": indices,
            "evidence_files": [str(by_index[i].get("file") or "") for i in indices],
        })
    for item in milestones:
        item["summary"] = item["summary"][:120]
    milestones.sort(key=lambda item: (item["date"], item["title"]))
    return milestones, dropped, ""
