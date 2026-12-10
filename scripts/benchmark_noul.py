"""实验：逐卡 Noul（一次只问「是否属于这张卡」）vs 一次 Choice 四选一。

动机：Choice 要求模型在几个相似选项间比较，而同一客户的两次交付描述高度相似，
模型容易选错或弃权。改成每张卡单独问「是否属于」，每题只聚焦一个判断。

两种问法：
    N1 只给卡片目标
    N2 给卡片目标 + 典型区分特征（管理员配卡时会写的「这个项目特有的词」）
对照组用 S1（标题+摘要）的 Choice。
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
)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from judge_benchmark import BELONGS, CARDS, EXCLUDE, HARD_NEGATIVES, basename, matches  # noqa: E402
from benchmark_hybrid import KEYWORDS                                    # noqa: E402


def ask_noul(provider, state, card, with_hints: bool) -> float:
    text = f"{card['name']}：{card['goal']}"
    if with_hints:
        hints = "、".join(KEYWORDS.get(card["project_id"], []))
        if hints:
            text += f"。典型特征：{hints}"
    payload = {"state": state,
               "questions": {"q": {"type": "noul",
                                   "instructions": f"这条工程记忆是否属于项目「{text}」？"}}}
    try:
        data = provider._post({**payload, "model": provider.model or ""})
    except Exception:                                        # noqa: BLE001
        return 0.0
    answer = (data.get("answers") or {}).get("q") or {}
    return float(answer.get("noul") or 0.0)


def main() -> int:
    client = OVClient(load_config())
    provider = provider_or_error()
    provider.model = "multilingual"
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

    options = [ProjectOption(c["project_id"], c["name"], c["goal"],
                             tuple(c.get("customers") or ()),
                             tuple(c.get("products") or ())) for c in CARDS]
    criteria = build_criteria(options)
    mapping = build_label_map(options)
    print(f"测试集 {len(cases)} 条，卡片 {len(CARDS)} 张\n")

    rows_choice, rows_n1, rows_n2 = [], [], []
    for index, case in enumerate(cases):
        feature = case["feature"]
        state = build_state(feature.match_input())
        expect = case["expect"]

        # 对照组：一次 Choice
        try:
            payload = provider._post({"state": state, "model": "multilingual",
                                      "questions": {"p": {"type": "choice",
                                                          "instructions": "这条工程记忆属于哪个项目？",
                                                          "criteria": criteria}}})
            ans = (payload.get("answers") or {}).get("p") or {}
            probs = {mapping.get(k, k): v for k, v in (ans.get("probabilities") or {}).items()}
            got = mapping.get(ans.get("choice"), ans.get("choice"))
        except Exception:                                    # noqa: BLE001
            probs, got = {}, "none"
        rows_choice.append({"expect": expect, "got": got,
                            "target_p": probs.get(expect, 0.0) if expect != "none"
                            else max((v for k, v in probs.items() if k != "none"), default=0.0),
                            "title": feature.title})

        # 逐卡 Noul
        for label, with_hints, bucket in (("N1", False, rows_n1), ("N2", True, rows_n2)):
            scores = {card["project_id"]: ask_noul(provider, state, card, with_hints)
                      for card in CARDS}
            best_card = max(scores, key=scores.get)
            if expect == "none":
                target = max(scores.values(), default=0.0)
            else:
                target = scores.get(expect, 0.0)
            bucket.append({"expect": expect, "got": best_card,
                           "target_p": target, "scores": scores, "title": feature.title})
        if (index + 1) % 10 == 0:
            print(f"  已处理 {index + 1}/{len(cases)}")

    def report(name, rows):
        pos = [r for r in rows if r["expect"] != "none"]
        neg = [r for r in rows if r["expect"] == "none"]
        best = None
        for threshold in [x / 100 for x in range(30, 91, 5)]:
            tp = sum(1 for r in pos if r["target_p"] >= threshold)
            fp = sum(1 for r in neg if r["target_p"] >= threshold)
            recall = tp / max(len(pos), 1)
            precision = tp / max(tp + fp, 1)
            f1 = 2 * precision * recall / max(precision + recall, 1e-9)
            if best is None or f1 > best[0]:
                best = (f1, threshold, recall, precision, tp, fp)
        print(f"  {name:16s} 最优F1={best[0]:.2f} @{best[1]:.2f}  "
              f"召回{best[2]:.0%} 精确{best[3]:.0%}  误归{best[5]}/{len(neg)}")
        print(f"  {'':16s} 阈值0.6 → 召回 {sum(1 for r in pos if r['target_p'] >= 0.6)}/{len(pos)}"
              f"，误归 {sum(1 for r in neg if r['target_p'] >= 0.6)}/{len(neg)}")
        return best

    print("\n" + "=" * 70)
    report("Choice 四选一", rows_choice)
    report("N1 逐卡Noul", rows_n1)
    report("N2 逐卡Noul+特征", rows_n2)
    print("=" * 70)

    print("\n=== 星巴克正样本：三种方案的目标概率 ===")
    for index, case in enumerate(cases):
        if not case["expect"].startswith("sbux"):
            continue
        print(f"  {rows_choice[index]['title'][:40]:42s} "
              f"Choice={rows_choice[index]['target_p']:.2f} "
              f"N1={rows_n1[index]['target_p']:.2f} N2={rows_n2[index]['target_p']:.2f}")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "benchmark_noul.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"choice": rows_choice, "noul1": rows_n1, "noul2": rows_n2},
                  handle, ensure_ascii=False, indent=2)
    print(f"\n明细 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
