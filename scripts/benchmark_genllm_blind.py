"""盲测：把卡片描述里的「具体技术词」去掉，看生成式模型还能不能判对。

为什么要做：上一轮 100% 全对，但那批卡片描述是我读过记忆后写的，
里面的词（账号类型/用户状态为空、通关状态、增量同步窗口）
可能直接把答案漏给了模型。

G3 用「管理员开工时能写出来的粗略描述」——不提具体字段名、不提具体现象，
只说是哪个客户、做什么方向。如果 G3 还能判对，说明模型真在理解；
如果掉下来，说明它也依赖字面重叠，那卡片描述就得写细。
"""

from __future__ import annotations

import json
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.compose import _chat, vlm_settings                       # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from benchmark_genllm import (                                          # noqa: E402
    BODY_LIMIT, WORKERS, build_prompt, judge, parse,
)
from judge_benchmark import BELONGS, CARDS, EXCLUDE, HARD_NEGATIVES, basename, matches  # noqa: E402

# 盲测卡片：只保留「哪个客户 + 什么方向」，不给具体字段名/现象
BLIND_CARDS = [
    {"project_id": "sbux-null-field", "name": "星巴克课程数据治理",
     "goal": "星巴克租户下的一个课程数据质量问题治理项目"},
    {"project_id": "sbux-pass-status", "name": "星巴克报表一致性修复",
     "goal": "星巴克租户下的一个报表与业务数据对不上的修复项目"},
    {"project_id": "fuyao-doc", "name": "福耀数据文档",
     "goal": "为福耀客户产出可交付的业务数据文档"},
    {"project_id": "zgsh-duration", "name": "中国双汇报表数据修复",
     "goal": "中国双汇租户下的一个报表数据修复项目"},
]


def build_blind_prompt(feature) -> str:
    lines = []
    for card in BLIND_CARDS:
        lines.append(f"- id: {card['project_id']}\n  名称：{card['name']}\n"
                     f"  目标：{card['goal']}")
    lines.append("- id: none\n  名称：不属于以上任何项目")
    cards = "\n".join(lines)
    body = (f"标题：{feature.title}\n摘要：{feature.summary}\n\n"
            f"正文：\n{(feature.text or '')[:BODY_LIMIT]}")
    return f"【项目候选】\n{cards}\n\n【待判定记忆】\n{body}\n\n请输出 JSON。"


SYSTEM = """你是工程记忆归档助手。判断一条工作记忆属于哪个项目。

「项目」是客户名下的一次具体交付。同一客户可能同时有多个项目，
必须靠记忆里的具体内容区分，不能只看客户名。

只能从给定项目里选，或判 none。只输出 JSON：
{"project_id": "...", "confidence": 0.0, "reason": "不超过30字"}
"""


def judge_blind(settings, feature) -> dict:
    started = time.time()
    try:
        reply = _chat([{"role": "system", "content": SYSTEM},
                       {"role": "user", "content": build_blind_prompt(feature)}],
                      settings, timeout=120)
    except Exception as exc:                                 # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:60]}",
                "sec": time.time() - started}
    parsed = parse(reply)
    if parsed is None:
        return {"ok": False, "error": "解析失败", "raw": (reply or "")[:160],
                "sec": time.time() - started}
    return {"ok": True, "project_id": parsed[0], "confidence": parsed[1],
            "raw": (reply or "")[:160], "sec": time.time() - started}


def main() -> int:
    client = OVClient(load_config())
    settings = vlm_settings()
    if not settings.get("api_key"):
        print("没有可用的生成式模型通道")
        return 2
    print(f"模型 {settings.get('model')}　盲测（卡片描述去掉了具体技术词）\n")

    users = [str(u.get("user_id") or "") for u in client.users() if u.get("user_id")]
    pool, seen = [], set()
    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if not uri or uri in seen:
                continue
            seen.add(uri)
            pool.append({"user": user, "entry": entry, "uri": uri, "name": basename(uri)})

    cases, used = [], set()
    for project_id, names in BELONGS.items():
        for wanted in names:
            found = [p for p in pool if matches(p["name"], wanted) and p["uri"] not in used]
            if found:
                used.add(found[0]["uri"])
                cases.append({**found[0], "expect": project_id})
    for wanted in HARD_NEGATIVES:
        found = [p for p in pool if matches(p["name"], wanted) and p["uri"] not in used]
        if found:
            used.add(found[0]["uri"])
            cases.append({**found[0], "expect": "none"})
    excluded = {p["uri"] for p in pool if any(matches(p["name"], n) for n in EXCLUDE)}
    rest = [p for p in pool if p["uri"] not in used and p["uri"] not in excluded]
    random.seed(20261126)
    for item in random.sample(rest, 8):
        cases.append({**item, "expect": "none"})

    for case in cases:
        try:
            body = client.read_content(case["user"], case["uri"])
        except OVError:
            body = ""
        case["feature"] = build_feature(case["entry"], body)

    print(f"测试集 {len(cases)} 条，并发 {WORKERS} …")
    started = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool_exec:
        outcomes = list(pool_exec.map(lambda c: judge_blind(settings, c["feature"]), cases))
    print(f"完成，{time.time() - started:.1f}s\n")

    pos = [(c, o) for c, o in zip(cases, outcomes) if c["expect"] != "none"]
    neg = [(c, o) for c, o in zip(cases, outcomes) if c["expect"] == "none"]
    hit = sum(1 for c, o in pos if o.get("ok") and o["project_id"] == c["expect"])
    wrong = sum(1 for c, o in pos if o.get("ok") and o["project_id"] not in ("none", c["expect"]))
    missed = sum(1 for c, o in pos if o.get("ok") and o["project_id"] == "none")
    fp = sum(1 for c, o in neg if o.get("ok") and o["project_id"] != "none")
    bad = sum(1 for _, o in zip(cases, outcomes) if not o.get("ok"))

    print("=" * 66)
    print(f"  正样本判对 {hit}/{len(pos)}，判错卡片 {wrong}，判 none {missed}")
    print(f"  负样本误归 {fp}/{len(neg)}；解析失败 {bad}")
    recall = hit / max(len(pos), 1)
    precision = hit / max(hit + fp, 1)
    print(f"  召回 {recall:.0%}　精确 {precision:.0%}")
    print("=" * 66)

    print("\n=== 逐条 ===")
    for case, outcome in zip(cases, outcomes):
        if not outcome.get("ok"):
            print(f"  ! 失败 {case['feature'].title[:40]}  {outcome.get('error')}")
            continue
        ok = "✓" if outcome["project_id"] == case["expect"] else "✗"
        print(f"  {ok} 期望={case['expect']:18s} 判={outcome['project_id']:18s} "
              f"conf={outcome['confidence']:.2f}  {case['feature'].title[:34]}")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "benchmark_genllm_blind.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump([{"expect": c["expect"], "title": c["feature"].title, **o}
                   for c, o in zip(cases, outcomes)], handle, ensure_ascii=False, indent=2)
    print(f"\n明细 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
