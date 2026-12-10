"""验证统一特征提取层：抽样真实记忆，统计结构命中率并打印样例。

只看「非空率」没有意义——兜底截断也非空，但截出来的往往是表格/JSON 残片。
这里统计的是**结构命中率**：有多少条真的命中了按类别定义的小节。

    python scripts/verify_features.py            # 默认每类抽 8 条
    python scripts/verify_features.py --sample 15
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config       # noqa: E402
from src.domain.tenantmem.features import (                        # noqa: E402
    build_feature, extract_summary_detail,
)

CATEGORIES = ("cases", "experiences", "events", "entities")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", default="alice")
    parser.add_argument("--sample", type=int, default=8)
    parser.add_argument("--show", type=int, default=2, help="每类打印几条样例")
    args = parser.parse_args()

    client = OVClient(load_config())
    stats = {"n": 0, "hit": 0, "fallback": 0, "empty": 0, "date": 0}
    started = time.time()

    for category in CATEGORIES:
        try:
            entries = client.list_memories(args.user, category=category)[:args.sample]
        except OVError as exc:
            print(f"{category}: 读取失败 {exc.message}")
            continue
        print(f"\n=== {category}（{len(entries)} 条）===")
        for index, entry in enumerate(entries):
            try:
                body = client.read_content(args.user, entry["uri"])
            except OVError:
                continue
            feature = build_feature(entry, body)
            summary, source = extract_summary_detail(category, body)
            stats["n"] += 1
            if not summary:
                stats["empty"] += 1
            elif source == "fallback":
                stats["fallback"] += 1
            else:
                stats["hit"] += 1
            if feature.date:
                stats["date"] += 1
            if index < args.show:
                print(f"  [{source}] {feature.title[:36]}")
                print(f"     date={feature.date or '—'} chars={feature.chars}")
                print(f"     summary={summary[:100]}")

    elapsed = time.time() - started
    n = max(stats["n"], 1)
    print("\n=== 汇总 ===")
    print(f"  样本 {stats['n']} 条，耗时 {elapsed:.1f}s（{elapsed / n:.2f}s/条）")
    print(f"  结构命中 {stats['hit']}（{stats['hit'] / n:.0%}）")
    print(f"  兜底截断 {stats['fallback']}（{stats['fallback'] / n:.0%}）")
    print(f"  空摘要   {stats['empty']}")
    print(f"  日期覆盖 {stats['date']}（{stats['date'] / n:.0%}）")
    print("  验收线：结构命中 ≥95%，events 日期 100%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
