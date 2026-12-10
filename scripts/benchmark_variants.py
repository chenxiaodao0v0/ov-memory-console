"""同一批测试集，对比三种配置，找「召回为什么这么低」。

A 现状：中文卡片 + 租户预筛
B 关预筛：4 张卡片全给模型（验证「预筛缩到 1~2 个」是帮忙还是帮倒忙）
C 双语卡片：卡片目标里补英文关键词 + 关预筛（验证跨语言是否真是瓶颈）

用同一批 29 条用例，同一批真值。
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
    ProjectOption, build_criteria, build_label_map, build_state,
    labels_from_keywords, landing_uri, match_by_keyword, narrow_projects,
)
from src.domain.tenantmem.project_service import _tenant_aliases         # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from judge_benchmark import (                                            # noqa: E402
    BELONGS, CARDS, EXCLUDE, HARD_NEGATIVES, basename, matches,
)


def variants(cards):
    """返回 {名称: 卡片列表}。双语版在 goal 里补英文关键词。"""
    english_goals = {
        "sbux-null-field": "Starbucks course learning detail table account_type / user_status "
                           "empty string remediation, 9.23 million rows backfill",
        "sbux-pass-status": "Starbucks course pass status inconsistency between V3 business table "
                            "and V4 summary, ETL incremental window missing history",
        "fuyao-doc": "Fuyao improvement proposal data documentation delivery: business logic doc, "
                     "column detail, data dictionary, ER diagram, table list, PDF package",
        "zgsh-duration": "ZGSh (China Shuanghui) learning watch duration repair: inflated duration, "
                         "zero value backfill, outlier cleanup, batched SQL on low-spec PostgreSQL",
    }
    bilingual = []
    for card in cards:
        extra = english_goals.get(card["project_id"], "")
        bilingual.append({**card, "goal": f"{card['goal']} / {extra}" if extra else card["goal"]})
    return {"A 中文卡片+预筛": (cards, True), "B 中文卡片+关预筛": (cards, False),
            "C 双语卡片+关预筛": (bilingual, False)}


def ask(provider, feature, cards, use_prefilter, tenants, settings):
    memory = feature.match_input()
    options = [ProjectOption(c["project_id"], c["name"], c["goal"],
                             tuple(c.get("customers") or ()),
                             tuple(c.get("products") or ())) for c in cards]

    hit = match_by_keyword(memory, options)
    if hit:
        return hit.project_id, {hit.project_id: 1.0}, "l1"

    all_products = []
    for c in cards:
        for prod in c.get("products") or ():
            if prod and prod not in all_products:
                all_products.append(prod)
    cust_ev, prod_ev = labels_from_keywords(
        {"title": feature.title, "summary": feature.summary,
         "text": feature.text, "uri": feature.uri}, tenants, all_products)

    candidates = list(options)
    if use_prefilter:
        narrowed = narrow_projects(options,
                                   customers=tuple(e.label for e in cust_ev),
                                   products=tuple(e.label for e in prod_ev),
                                   memory_date=str(memory.get("date") or ""),
                                   grace_days=int(settings.get("date_grace_days") or 0))
        candidates = list(narrowed.candidates)
        if not candidates:
            return "none", {}, "skip"
        if len(candidates) == 1 and len(options) > 1:
            chosen = candidates[0].project_id
            candidates += [o for o in options if o.project_id != chosen][:2]

    criteria = build_criteria(candidates)
    mapping = build_label_map(candidates)
    try:
        outcome = provider.ask_choice(build_state(memory),
                                      "这条工程记忆属于哪个项目？", criteria)
    except Exception:                                        # noqa: BLE001
        return "none", {}, "error"
    probs = {mapping.get(label, label): prob for label, prob in outcome.probabilities}
    return mapping.get(outcome.choice, "none"), probs, "l2"


def main() -> int:
    client = OVClient(load_config())
    settings = jev_settings()
    provider = provider_or_error()
    tenants = _tenant_aliases()
    try:
        provider.health()
    except Exception as exc:                                 # noqa: BLE001
        print(f"Jev 不可用：{exc}")
        return 2

    # 组装测试集（与 judge_benchmark 同一套逻辑）
    users = [str(u.get("user_id") or "") for u in client.users() if u.get("user_id")]
    pool, seen = [], set()
    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = str(entry.get("entry", entry).get("uri") or "")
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
            cases.append({**found[0], "expect": "none", "kind": "neg-same-tenant"})
    excluded = {p["uri"] for p in pool if any(matches(p["name"], n) for n in EXCLUDE)}
    cands = [p for p in pool if p["uri"] not in used and p["uri"] not in excluded]
    random.seed(20261126)
    for item in random.sample(cands, 8):
        cases.append({**item, "expect": "none", "kind": "neg-unrelated"})

    # 预读正文，避免重复 IO
    for case in cases:
        try:
            body = client.read_content(case["user"], case["uri"])
        except OVError:
            body = ""
        case["feature"] = build_feature(case["entry"], body)

    print(f"测试集 {len(cases)} 条\n")
    results = {}
    for name, (cards, use_prefilter) in variants(CARDS).items():
        rows = []
        for case in cases:
            got, probs, stage = ask(provider, case["feature"], cards, use_prefilter,
                                    tenants, settings)
            expect = case["expect"]
            target_p = (probs.get(expect, 0.0) if expect != "none"
                        else max((v for k, v in probs.items() if k != "none"), default=0.0))
            rows.append({**{k: case[k] for k in ("expect", "kind")},
                         "title": case["feature"].title, "got": got,
                         "target_p": target_p, "stage": stage})
        results[name] = rows
        print(f"  跑完 {name}")

    print()
    for name, rows in results.items():
        pos = [r for r in rows if r["expect"] != "none"]
        neg = [r for r in rows if r["expect"] == "none"]
        print(f"\n{'=' * 70}\n{name}\n{'=' * 70}")
        best = (0, 0, 0, 0, 0)
        for threshold in [x / 100 for x in range(30, 91, 5)]:
            tp = sum(1 for r in pos if r["target_p"] >= threshold)
            fp = sum(1 for r in neg if r["target_p"] >= threshold)
            recall = tp / max(len(pos), 1)
            precision = tp / max(tp + fp, 1)
            f1 = 2 * precision * recall / max(precision + recall, 1e-9)
            if f1 > best[0]:
                best = (f1, threshold, recall, precision, tp, fp)
        print(f"  最优 F1={best[0]:.2f} @阈值{best[1]:.2f} → 召回{best[2]:.0%} "
              f"精确{best[3]:.0%} (TP={best[4]} FP={best[5]})")
        print(f"  当前阈值0.70：召回 "
              f"{sum(1 for r in pos if r['target_p'] >= 0.7) / max(len(pos), 1):.0%}，"
              f"误判 {sum(1 for r in neg if r['target_p'] >= 0.7)}/{len(neg)}")
        print("  正样本目标概率：", " ".join(f"{r['target_p']:.2f}" for r in
                                        sorted(pos, key=lambda x: -x["target_p"])))

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "benchmark_variants.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(results, handle, ensure_ascii=False, indent=2)
    print(f"\n明细 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
