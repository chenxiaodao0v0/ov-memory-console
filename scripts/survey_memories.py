"""清点记忆池：找出真实的分组线索，为「自己当考官」准备素材。

输出：
  1. 总量、按类别分布
  2. 命中了哪些租户、各多少条
  3. 每个租户下的标题样本（供人工归纳项目）
  4. 没命中租户的标题高频词
"""

from __future__ import annotations

import json
import os
import re
import re as _re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402
from src.paths import ROOT                                               # noqa: E402

STOPWORDS = set("""
the a an and or of for to in on with by from is are was were be been
fix bug data test add update remove change support use using new
md summary overview index readme untitled document
""".split())


def load_tenants() -> dict[str, list[str]]:
    try:
        raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        table = raw.get("tenant_tenants") or {}
    except Exception:                                        # noqa: BLE001
        table = {}
    return {str(k): [str(a) for a in (v or []) if str(a).strip()]
            for k, v in table.items() if str(k).strip()}


def tokens(text: str) -> list[str]:
    parts = _re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", (text or "").lower())
    out = []
    for part in parts:
        if not part or part in STOPWORDS:
            continue
        if part.isascii() and len(part) < 3:
            continue
        if part.isdigit():
            continue
        out.append(part)
    return out


def main() -> int:
    client = OVClient(load_config())
    tenants = load_tenants()
    users = [str(u.get("user_id") or "") for u in client.users()]
    users = [u for u in users if u]
    print(f"用户 {len(users)} 个；租户词表 {len(tenants)} 个\n")

    by_category: Counter = Counter()
    by_user: Counter = Counter()
    by_tenant: Counter = Counter()
    tenant_titles: dict[str, list[str]] = {}
    loose_titles: list[str] = []
    total = 0
    seen: set[str] = set()

    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        by_user[user] = len(entries)
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if not uri or uri in seen:
                continue
            seen.add(uri)
            total += 1
            category = str(entry.get("category") or "?")
            by_category[category] += 1
            title = str(entry.get("title") or entry.get("name") or "").strip()
            raw_name = uri.rsplit("/", 1)[-1]
            # 租户判定：中文名或租户ID出现在标题/文件名里
            haystack = f"{title} {raw_name}".lower()
            hit = ""
            for name, ids in tenants.items():
                if name in haystack:
                    hit = name
                    break
                if any(i.lower() in haystack for i in ids):
                    hit = name
                    break
            if hit:
                by_tenant[hit] += 1
                tenant_titles.setdefault(hit, []).append(title or raw_name)
            else:
                loose_titles.append(title or raw_name)

    print(f"=== 总量 {total} 条 ===")
    print("按类别:", dict(by_category.most_common()))
    print("\n按用户:", dict(by_user.most_common(8)))
    print(f"\n=== 命中租户 {sum(by_tenant.values())} 条，分布 ===")
    for name, count in by_tenant.most_common(30):
        print(f"  {name:8s} {count:4d}")

    print("\n=== 各租户标题样本（用于归纳项目卡片）===")
    for name, count in by_tenant.most_common(8):
        print(f"\n--- {name}（{count} 条）")
        for title in tenant_titles[name][:12]:
            print(f"    {title[:76]}")

    print(f"\n=== 未命中租户 {len(loose_titles)} 条的标题高频词 ===")
    counter: Counter = Counter()
    for title in loose_titles:
        for token in tokens(title):
            counter[token] += 1
    for word, count in counter.most_common(40):
        print(f"  {word:28s} {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
