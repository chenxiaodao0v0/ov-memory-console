"""租户记忆归集 · dry-run（只出报告，不写任何文件）

用 `src/domain/tenantmem/rules.py` 的判定规则扫存量记忆，统计：
  - 命中哪个租户（一期归集对象）
  - 哪些是「疑似租户但不在白名单」（白名单扩充的输入）
  - 其余跳过（不是租户经验）

在 openviking 容器内跑：

    python3 dryrun_tenant_memory.py --user alice
    python3 dryrun_tenant_memory.py --user alice --report /tmp/out.json

也可以本地跑（把 --root 指向容器导出的目录）。
"""

import argparse
import io
import json
import os
import sys
from collections import Counter

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# 允许从仓库根或容器 /tmp 两种方式导入
for candidate in (os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "/tmp/tenantmem"):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from src.domain.tenantmem.rules import (                    # noqa: E402
    compile_tenants, detect_suspect, match_tenant,
)

# 一期白名单：从 team-ai 的 exe-business-docs 目录名抽取（6 个），人工确认后入配置。
DEFAULT_TENANTS = {
    "星巴克": ["starbucks", "sbux"],
    "乐高": ["lego"],
    "福耀": ["fuyao"],
    "喜茶": ["heytea"],
    "波司登": ["bsd"],
    "快乐蜂": ["jfcchina"],
}


def load_tenants(config_path: str = "") -> dict:
    """读 config.json 的 tenant_tenants；读不到就用内置兜底。

    白名单是配置不是代码——脚本和控制台必须读同一份，
    否则会出现「控制台能归集的脚本识别不出来」这种对不上的情况。
    """
    path = config_path or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")
    try:
        raw = json.load(open(path, encoding="utf-8"))
        configured = raw.get("tenant_tenants") or {}
        if configured:
            return {str(k): [str(a) for a in (v or [])] for k, v in configured.items()}
    except Exception:                                        # noqa: BLE001
        pass
    return dict(DEFAULT_TENANTS)

def title_of(path: str) -> str:
    """取记忆标题（第一个 `# ` 行）；没有则用文件名。"""
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line.startswith("# "):
                    return line[2:].strip()
    except Exception:                                        # noqa: BLE001
        pass
    return os.path.basename(path)[:-3]


def scan(root: str, user: str, tenants: dict) -> dict:
    base = os.path.join(root, "user", user, "memories")
    if not os.path.isdir(base):
        return {"error": f"目录不存在: {base}"}

    index = compile_tenants(tenants)
    files = []
    for walk_root, _dirs, names in os.walk(base):
        for name in names:
            if name.endswith(".md") and not name.startswith("."):
                files.append(os.path.join(walk_root, name))
    files.sort()

    hits, suspects, skipped = [], [], 0
    for path in files:
        rel = os.path.relpath(path, base)
        entry = {"uri": f"viking://user/{user}/memories/{rel.replace(os.sep, '/')}",
                 "title": title_of(path),
                 "category": rel.split(os.sep)[0]}
        match = match_tenant(entry, index)
        if match:
            hits.append({**entry, "tenant": match.tenant,
                         "alias": match.alias, "source": match.source})
            continue
        suspect = detect_suspect(entry, index)
        if suspect:
            suspects.append({**entry, "hint_zh": suspect.hint_zh,
                             "hint_en": suspect.hint_en})
            continue
        skipped += 1

    return {"user": user, "scanned": len(files), "hits": hits,
            "suspects": suspects, "skipped": skipped}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", default="alice", help="逗号分隔可指定多个")
    parser.add_argument("--root", default="/app/.openviking/data/viking/demo")
    parser.add_argument("--report", default="/tmp/tenant_memory_dryrun.json")
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--config", default="", help="config.json 路径")
    args = parser.parse_args()

    users = [u.strip() for u in args.user.split(",") if u.strip()]
    all_hits, all_suspects = [], []
    total_scanned = total_skipped = 0

    for user in users:
        result = scan(args.root, user, load_tenants(args.config))
        if result.get("error"):
            print(f"[{user}] {result['error']}")
            continue
        total_scanned += result["scanned"]
        total_skipped += result["skipped"]
        all_hits += result["hits"]
        all_suspects += result["suspects"]
        print(f"[{user}] 扫描 {result['scanned']}  命中 {len(result['hits'])}  "
              f"疑似 {len(result['suspects'])}  跳过 {result['skipped']}")

    by_tenant = Counter(hit["tenant"] for hit in all_hits)
    by_category = Counter(hit["category"] for hit in all_hits)
    rate = len(all_hits) / total_scanned * 100 if total_scanned else 0

    print()
    print("=" * 58)
    print(" 租户记忆 dry-run")
    print("=" * 58)
    print(f"  扫描总数      {total_scanned:>6}")
    print(f"  租户命中      {len(all_hits):>6}  {rate:.2f}%")
    print(f"  疑似租户      {len(all_suspects):>6}")
    print(f"  跳过          {total_skipped:>6}")
    print()
    print("-" * 58)
    print(" 按租户")
    print("-" * 58)
    for name, count in by_tenant.most_common():
        print(f"   {name:<10} {count:>4}")
    print()
    print("-" * 58)
    print(" 按记忆类别")
    print("-" * 58)
    for name, count in by_category.most_common():
        print(f"   {name:<14} {count:>4}")

    if all_hits:
        print()
        print("-" * 58)
        print(f" 命中样本（最多 {args.samples} 条，供零误报核对）")
        print("-" * 58)
        for hit in all_hits[: args.samples]:
            print(f"   [{hit['tenant']}] {hit['title'][:46]}")

    if all_suspects:
        print()
        print("-" * 58)
        print(f" 疑似租户（白名单候选，最多 {args.samples} 条）")
        print("-" * 58)
        for item in all_suspects[: args.samples]:
            print(f"   {item['hint_zh']}（{item['hint_en']}）  ← {item['title'][:36]}")

    report = {
        "users": users,
        "tenants": list(load_tenants(args.config)),
        "scanned": total_scanned,
        "hits": len(all_hits),
        "hit_rate": round(rate, 4),
        "suspects": len(all_suspects),
        "skipped": total_skipped,
        "by_tenant": dict(by_tenant),
        "by_category": dict(by_category),
        "hit_samples": all_hits[:50],
        "suspect_samples": all_suspects[:50],
    }
    with open(args.report, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print()
    print(f" 报告: {args.report}")
    print("=" * 58)
    return 0


if __name__ == "__main__":
    sys.exit(main())
