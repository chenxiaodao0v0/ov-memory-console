"""实验：把整条记忆交给 Jev，而不是只给标题+摘要。

之前的 build_state 只放 title + summary（摘要被截到 300 字），
可能丢掉了关键的区分信息。这里对比五种 state 打包方式，同一批 29 条用例、同一批卡片。

同时记录模型报告的 state_tokens / truncated，看它真正吃进去多少。
"""

from __future__ import annotations

import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402
from src.domain.tenantmem.project_service import jev_settings, provider_or_error  # noqa: E402
from src.domain.tenantmem.semantic import (                              # noqa: E402
    ProjectOption, build_criteria, build_label_map,
)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from judge_benchmark import BELONGS, CARDS, EXCLUDE, HARD_NEGATIVES, basename, matches  # noqa: E402

QUESTION = "这条工程记忆属于哪个项目？"


def state_variants(feature) -> dict[str, dict]:
    """五种 state 打包方式。"""
    title = feature.title or ""
    summary = feature.summary or ""
    body = feature.text or ""
    return {
        "S1 标题+摘要（现状）": {"title": title, "summary": summary},
        "S2 +正文1500": {"title": title, "summary": summary, "body": body[:1500]},
        "S3 +正文4000": {"title": title, "summary": summary, "body": body[:4000]},
        "S4 仅全文3000": {"body": body[:3000]},
        "S5 标题+摘要+正文+类别": {"title": title, "summary": summary,
                                  "body": body[:3000], "category": feature.category},
    }


def ask(provider, state, criteria, mapping):
    """直接打 provider，返回 (项目id 或 none, 概率分布, usage)。"""
    try:
        payload = provider._post({"state": state, "model": provider.model or "",
                                  "questions": {"p": {"type": "choice",
                                                      "instructions": QUESTION,
                                                      "criteria": criteria}}})
    except Exception as exc:                                 # noqa: BLE001
        return "none", {}, {"error": str(exc)[:60]}
    answer = (payload.get("answers") or {}).get("p") or {}
    choice = answer.get("choice")
    probs = {mapping.get(k, k): v for k, v in (answer.get("probabilities") or {}).items()}
    return mapping.get(choice, choice), probs, payload.get("usage") or {}


def main() -> int:
    client = OVClient(load_config())
    settings = jev_settings()
    provider = provider_or_error()
    provider.model = "multilingual"
    try:
        provider.health()
    except Exception as exc:                                 # noqa: BLE001
        print(f"Jev 不可用：{exc}")
        return 2

    # 组装测试集（与 judge_benchmark 完全一致）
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
                cases.append({**found[0], "expect": project_id, "kind": "pos"})
    for wanted in HARD_NEGATIVES:
        found = [p for p in pool if matches(p["name"], wanted) and p["uri"] not in used]
        if found:
            used.add(found[0]["uri"])
            cases.append({**found[0], "expect": "none", "kind": "neg-same"})
    excluded = {p["uri"] for p in pool if any(matches(p["name"], n) for n in EXCLUDE)}
    rest = [p for p in pool if p["uri"] not in used and p["uri"] not in excluded]
    random.seed(20261126)
    for item in random.sample(rest, 8):
        cases.append({**item, "expect": "none", "kind": "neg-unrel"})

    for case in cases:
        try:
            body = client.read_content(case["user"], case["uri"])
        except OVError:
            body = ""
        case["feature"] = build_feature(case["entry"], body)

    options = [ProjectOption(c["project_id"], c["name"], c["goal"],
                             tuple(c.get("customers") or ()),
                             tuple(c.get("products") or ())) for c in CARDS]
    criteria = build_criteria(options)
    mapping = build_label_map(options)
    print(f"测试集 {len(cases)} 条；卡片 {len(CARDS)} 张\n")

    results: dict[str, list[dict]] = {}
    for variant in state_variants(cases[0]["feature"]):
        rows = []
        tokens, truncated = [], 0
        for case in cases:
            state = state_variants(case["feature"])[variant]
            got, probs, usage = ask(provider, state, criteria, mapping)
            expect = case["expect"]
            target_p = (probs.get(expect, 0.0) if expect != "none"
                        else max((v for k, v in probs.items() if k != "none"), default=0.0))
            if usage.get("state_tokens"):
                tokens.append(usage["state_tokens"])
            if usage.get("truncated"):
                truncated += 1
            rows.append({"expect": expect, "kind": case["kind"], "got": got,
                         "target_p": target_p, "title": case["feature"].title})
        results[variant] = rows
        avg_tokens = sum(tokens) / len(tokens) if tokens else 0
        print(f"  跑完 {variant}  state_tokens均值={avg_tokens:.0f}  "
              f"被截断={truncated} 条")

    print("\n" + "=" * 82)
    print(f"{'state 打包方式':26s} {'阈值':>5s} {'召回':>6s} {'精确':>6s} {'F1':>5s} {'误归':>5s}")
    print("-" * 82)
    for variant, rows in results.items():
        pos = [r for r in rows if r["expect"] != "none"]
        neg = [r for r in rows if r["expect"] == "none"]
        best = None
        for threshold in [x / 100 for x in range(40, 91, 5)]:
            tp = sum(1 for r in pos if r["target_p"] >= threshold)
            fp = sum(1 for r in neg if r["target_p"] >= threshold)
            recall = tp / max(len(pos), 1)
            precision = tp / max(tp + fp, 1)
            f1 = 2 * precision * recall / max(precision + recall, 1e-9)
            if best is None or f1 > best[0]:
                best = (f1, threshold, recall, precision, tp, fp)
        print(f"{variant:26s} {best[1]:5.2f} {best[2]:6.0%} {best[3]:6.0%} "
              f"{best[0]:5.2f} {best[5]:5d}")
    print("=" * 82)

    print("\n=== 各方案在阈值 0.60 下的召回 ===")
    for variant, rows in results.items():
        pos = [r for r in rows if r["expect"] != "none"]
        neg = [r for r in rows if r["expect"] == "none"]
        tp = sum(1 for r in pos if r["target_p"] >= 0.6)
        fp = sum(1 for r in neg if r["target_p"] >= 0.6)
        print(f"  {variant:26s} 召回 {tp}/{len(pos)}={tp / len(pos):.0%}  误归 {fp}/{len(neg)}")

    print("\n=== 正样本目标概率对比（看哪些记忆被救回来了）===")
    names = [r["title"][:34] for r in results[list(results)[0]]]
    variants = list(results)
    print(f"  {'记忆':36s} " + " ".join(f"{v.split()[0]:>7s}" for v in variants))
    for index, name in enumerate(names):
        cells = []
        for variant in variants:
            row = results[variant][index]
            cells.append(f"{row['target_p']:7.2f}")
        marker = "" if results[variants[0]][index]["expect"] == "none" else ""
        print(f"  {name:36s} " + " ".join(cells) + marker)

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "benchmark_state.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(results, handle, ensure_ascii=False, indent=2)
    print(f"\n明细 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
