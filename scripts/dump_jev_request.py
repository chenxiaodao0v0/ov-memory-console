"""把「向 Jev 提问」的真实请求体打印出来。

两条路径都抓：
    A 走 Jev（laya）：decide_memory → decide → HttpJevProvider.ask_choice
    B 走生成式大模型（当前默认）：decide_memory → genllm.judge

用真实项目 sbux-course-fix 和真实记忆，不编造。
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, load_config
from src.domain.tenantmem.features import build_feature
from src.domain.tenantmem.project_service import (
    _tenant_aliases, collect_candidates, jev_settings,
)
from src.domain.tenantmem.projects import list_projects
from src.domain.tenantmem.semantic import (
    ProjectOption, build_criteria, build_state, decide,
)
from src.domain.tenantmem.semantic.provider import HttpJevProvider


def main() -> int:
    client = OVClient(load_config())
    key, _ = client.admin_key()
    settings = jev_settings()
    tenants = _tenant_aliases()

    projects = list_projects(client, key)
    target = next((p for p in projects if p["project_id"] == "sbux-course-fix"), None)
    if target is None:
        print("缺少项目 sbux-course-fix")
        return 1

    cands = collect_candidates(client, key, target, limit=1)
    if not cands:
        print("没有候选记忆")
        return 1
    item = cands[0]
    # collect_candidates 只返回元数据，正文按需读
    body = client.read_content(item["user"], item["entry"]["uri"])
    feature = build_feature(item["entry"], body)

    options = [
        ProjectOption(p["project_id"], p.get("name", ""), p.get("goal", ""),
                      tuple(p.get("customers") or ()), tuple(p.get("products") or ()),
                      str(p.get("started_at") or ""), str(p.get("ended_at") or ""))
        for p in projects
    ]

    print("=" * 78)
    print("被测记忆（真实数据）")
    print("=" * 78)
    print(f"  title   : {feature.title}")
    print(f"  summary : {feature.summary[:120]}")
    print(f"  category: {feature.category}")
    print(f"  uri     : {feature.uri}")
    print(f"  body    : {len(body)} 字（送进 state 的是摘要，不是全文）")

    # ---------- A：Jev 路径的请求体 ----------
    print("\n" + "=" * 78)
    print("A 走 Jev（laya）—— 实际发出的请求体")
    print("=" * 78)
    state = build_state(feature.match_input())
    criteria = build_criteria(options)
    payload = {
        "state": state,
        "questions": {
            "p": {
                "type": "choice",
                "instructions": "这条工程记忆属于哪个项目？",
                "criteria": criteria,
            }
        },
    }
    print(f"POST {{base_url}}/v1/systemone")
    print("Content-Type: application/json")
    print("\n" + json.dumps(payload, ensure_ascii=False, indent=2))

    print("\n--- 说明 ---")
    print(f"  state 只有 {len(state)} 个字段：{list(state)}")
    print(f"  criteria 有 {len(criteria)} 个选项：")
    for label, desc in criteria.items():
        print(f"    {label!r:22s} → {desc[:60]}{'...' if len(desc) > 60 else ''}")

    # ---------- B：真实发一次 Jev，看返回 ----------
    print("\n" + "=" * 78)
    print("B 真实调用 Jev（本地 sidecar 8788）")
    print("=" * 78)
    try:
        provider = HttpJevProvider("http://127.0.0.1:8788", "", timeout=60)
        outcome = provider.ask_choice(state, "这条工程记忆属于哪个项目？", criteria)
        print(f"  choice      = {outcome.choice}")
        print(f"  probability = {outcome.probability:.4f}   (probabilities[choice])")
        print(f"  confidence  = {outcome.confidence:.4f}   (分布集中度，分档用这个)")
        print(f"  分布        = {[(k, round(v, 3)) for k, v in outcome.probabilities]}")
        verdict = decide(feature.match_input(), options, provider,
                         auto=settings["auto_threshold"],
                         review=settings["review_threshold"])
        print(f"  → 分档      = {verdict.decision}"
              f"（auto≥{settings['auto_threshold']} / review≥{settings['review_threshold']}）")
    except Exception as exc:                                  # noqa: BLE001
        print(f"  调用失败：{type(exc).__name__} {exc}")

    # ---------- C：genllm 路径的 prompt ----------
    print("\n" + "=" * 78)
    print("C 走生成式大模型（当前默认）—— 实际发出的 prompt")
    print("=" * 78)
    from src.domain.tenantmem.semantic import genllm
    print("--- system ---")
    print(genllm.SYSTEM)
    print("\n--- user ---")
    print(genllm._prompt(feature.match_input(), options))

    print("\n--- 说明 ---")
    print("  生成式大模型是**拼一段自然语言 prompt**，不是结构化 criteria；")
    print("  它输出 JSON 字符串，我们解析。这条路径没有 probability/confidence 之分。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
