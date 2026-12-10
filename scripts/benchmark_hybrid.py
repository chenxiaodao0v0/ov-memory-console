"""验证：同客户多项目靠「卡片关键词」区分，比靠模型更靠谱。

三种方案，同一批 29 条用例：
    K 纯关键词：每张卡片配几个区分性关键词，标题/摘要/URI 命中任一即归属
    J 纯 Jev：4 张卡片全给模型（上一轮最优 F1=0.57 的配置）
    H 混合：关键词先定案；没命中再交给 Jev

如果 H 明显优于 J，说明架构该改成「关键词做同客户区分 + 模型做跨域判断」。
"""

from __future__ import annotations

import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402
from src.domain.tenantmem.project_service import _tenant_aliases, jev_settings, provider_or_error  # noqa: E402
from src.domain.tenantmem.rules import match_alias                       # noqa: E402
from src.domain.tenantmem.semantic import (                              # noqa: E402
    ProjectOption, build_criteria, build_label_map, build_state,
)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from judge_benchmark import BELONGS, CARDS, EXCLUDE, HARD_NEGATIVES, basename, matches  # noqa: E402

# 每张卡片的区分性关键词 —— 管理员配项目时会写的「这个项目特有的词」
KEYWORDS = {
    "sbux-null-field": ["空值", "account_type", "user_status", "空字符串", "回填",
                        "null_field", "empty_field", "空字段", "清扫"],
    "sbux-pass-status": ["通关", "pass_status", "pass status", "未开始", "通过状态",
                         "pass_status_missed", "status_mismatch"],
    "fuyao-doc": ["改善提案", "ER图", "ER 图", "数据字典", "交付", "schema_doc",
                  "er_doc", "数据文档", "表说明"],
    "zgsh-duration": ["zgsh", "双汇", "学习时长", "watch_duration", "duration"],
}


def keyword_hit(feature, card_id: str) -> bool:
    text = f"{feature.title}\n{feature.summary}\n{feature.uri}"
    for word in KEYWORDS[card_id]:
        if word.isascii():
            if match_alias(text, word):
                return True
        elif word in text:
            return True
    return False


def decide_keyword(feature) -> tuple[str, str]:
    """返回 (项目id 或 none, 命中说明)。多个卡片同时命中则视为不确定。"""
    hits = [cid for cid in KEYWORDS if keyword_hit(feature, cid)]
    if len(hits) == 1:
        return hits[0], f"关键词命中 {hits[0]}"
    if len(hits) > 1:
        return "none", f"多卡片同时命中，弃权：{hits}"
    return "none", "无关键词命中"


def decide_jev(feature, provider, tenants, settings) -> tuple[str, dict]:
    memory = feature.match_input()
    options = [ProjectOption(c["project_id"], c["name"], c["goal"],
                             tuple(c.get("customers") or ()),
                             tuple(c.get("products") or ())) for c in CARDS]
    criteria = build_criteria(options)
    mapping = build_label_map(options)
    try:
        outcome = provider.ask_choice(build_state(memory),
                                      "这条工程记忆属于哪个项目？", criteria)
    except Exception:                                        # noqa: BLE001
        return "none", {}
    probs = {mapping.get(label, label): prob for label, prob in outcome.probabilities}
    return mapping.get(outcome.choice, "none"), probs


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

    # 组装测试集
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
    cands = [p for p in pool if p["uri"] not in used and p["uri"] not in excluded]
    random.seed(20261126)
    for item in random.sample(cands, 8):
        cases.append({**item, "expect": "none", "kind": "neg-unrel"})

    for case in cases:
        try:
            body = client.read_content(case["user"], case["uri"])
        except OVError:
            body = ""
        case["feature"] = build_feature(case["entry"], body)

    print(f"测试集 {len(cases)} 条（正 {sum(1 for c in cases if c['expect'] != 'none')}，"
          f"负 {sum(1 for c in cases if c['expect'] == 'none')}）\n")

    results = {"K 纯关键词": [], "J 纯Jev": [], "H 混合": []}
    for case in cases:
        feature = case["feature"]
        k_id, k_note = decide_keyword(feature)
        j_id, j_probs = decide_jev(feature, provider, tenants, settings)
        h_id = k_id if k_id != "none" else (j_id if j_probs.get(j_id, 0) >= 0.55 else "none")
        results["K 纯关键词"].append({**{x: case[x] for x in ("expect", "kind")},
                                     "got": k_id, "note": k_note,
                                     "title": feature.title})
        results["J 纯Jev"].append({**{x: case[x] for x in ("expect", "kind")},
                                  "got": j_id if j_probs.get(j_id, 0) >= 0.55 else "none",
                                  "note": f"p={j_probs.get(j_id, 0):.2f}",
                                  "title": feature.title})
        results["H 混合"].append({**{x: case[x] for x in ("expect", "kind")},
                                 "got": h_id,
                                 "note": f"关键词:{k_note[:20]} / jev={j_probs.get(j_id, 0):.2f}",
                                 "title": feature.title})

    print("=" * 74)
    for name, rows in results.items():
        pos = [r for r in rows if r["expect"] != "none"]
        neg = [r for r in rows if r["expect"] == "none"]
        tp = sum(1 for r in pos if r["got"] == r["expect"])
        fp = sum(1 for r in neg if r["got"] != "none")
        wrong_card = sum(1 for r in pos if r["got"] not in ("none", r["expect"]))
        recall = tp / max(len(pos), 1)
        precision = tp / max(tp + fp, 1)
        f1 = 2 * precision * recall / max(precision + recall, 1e-9)
        print(f"{name:12s} 召回 {recall:5.0%} ({tp}/{len(pos)})  "
              f"精确 {precision:5.0%}  F1 {f1:.2f}  "
              f"误归 {fp}/{len(neg)}  判给错卡片 {wrong_card}")
    print("=" * 74)

    print("\n=== 混合方案逐条（星巴克重点看）===")
    for r in results["H 混合"]:
        if r["expect"].startswith("sbux") or r["expect"] == "none":
            ok = "✓" if r["got"] == r["expect"] else "✗"
            print(f"  {ok} 期望={r['expect']:18s} 实际={r['got']:18s} {r['title'][:40]}")
            if ok == "✗":
                print(f"      {r['note']}")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "benchmark_hybrid.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"keywords": KEYWORDS, "results": results}, handle, ensure_ascii=False, indent=2)
    print(f"\n明细 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
