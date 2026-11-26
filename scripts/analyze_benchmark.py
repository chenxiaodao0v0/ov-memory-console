"""离线分析 benchmark 结果：扫阈值，找最优工作点。

benchmark 已经把「期望卡片在模型眼里的概率」记进 expect_prob，
这里直接扫阈值，不用再调模型。
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "data", "judge_test_result.json")


def main() -> int:
    data = json.load(open(RESULT, encoding="utf-8"))
    rows = data["rows"]
    cards = {c["project_id"] for c in data["cards"]}

    pos = [r for r in rows if r["expect"] != "none"]
    neg = [r for r in rows if r["expect"] == "none"]
    print(f"样本：正 {len(pos)} 条，负 {len(neg)} 条\n")

    print("=== 期望卡片的概率分布 ===")
    print("  正样本（应被判给该卡片）：")
    for r in sorted(pos, key=lambda x: -x["expect_prob"]):
        tag = "✓" if r["got"] == r["expect"] else ("错卡片" if r["got"] != "none" else "漏判")
        print(f"    {r['expect_prob']:.3f}  {tag:6s} {r['title'][:50]}")
    print("\n  负样本（不应判给任何卡片，记最高非 none 概率）：")
    for r in sorted(neg, key=lambda x: -x["expect_prob"]):
        print(f"    {r['expect_prob']:.3f}  [{r['kind'][:18]:18s}] {r['title'][:44]}")

    print("\n=== 阈值扫描（判定 = 概率 ≥ 阈值）===")
    print(f"{'阈值':>6s} {'真阳':>5s} {'假阳':>5s} {'召回':>7s} {'精确':>7s} {'F1':>6s}")
    best = None
    for threshold in [x / 100 for x in range(30, 96, 5)]:
        tp = sum(1 for r in pos if r["expect_prob"] >= threshold)
        fp = sum(1 for r in neg if r["expect_prob"] >= threshold)
        recall = tp / max(len(pos), 1)
        precision = tp / max(tp + fp, 1)
        f1 = 2 * precision * recall / max(precision + recall, 1e-9)
        flag = ""
        if best is None or f1 > best[1]:
            best = (threshold, f1, recall, precision, tp, fp)
        print(f"{threshold:6.2f} {tp:5d} {fp:5d} {recall:7.0%} {precision:7.0%} {f1:6.2f}{flag}")

    if best:
        print(f"\n最优 F1：阈值 {best[0]:.2f} → 召回 {best[2]:.0%}、精确 {best[3]:.0%} "
              f"（TP={best[4]} FP={best[5]}）")

    # 两档设计：自动 / 复核
    print("\n=== 两档阈值（自动 / 复核）组合 ===")
    print(f"{'自动':>6s} {'复核':>6s} {'自动判对':>8s} {'复核区判对':>10s} {'误判(负)':>9s}")
    for auto in (0.90, 0.80, 0.75, 0.70):
        for review in (0.60, 0.55, 0.50):
            if review >= auto:
                continue
            auto_tp = sum(1 for r in pos if r["expect_prob"] >= auto)
            review_tp = sum(1 for r in pos if review <= r["expect_prob"] < auto)
            fp = sum(1 for r in neg if r["expect_prob"] >= review)
            print(f"{auto:6.2f} {review:6.2f} {auto_tp:8d} {review_tp:10d} {fp:9d}")

    # 分卡片看：期望概率是否够得到阈值
    print("\n=== 分卡片：期望概率中位数 ===")
    for card in data["cards"]:
        pid = card["project_id"]
        sub = [r["expect_prob"] for r in pos if r["expect"] == pid]
        if not sub:
            continue
        sub.sort()
        print(f"  {card['name']:22s} n={len(sub)}  中位={sub[len(sub) // 2]:.3f}  "
              f"最高={sub[-1]:.3f}  最低={sub[0]:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
