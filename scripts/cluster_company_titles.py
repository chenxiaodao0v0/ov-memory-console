"""从公司记忆池的标题里发现真实的工作聚类，供人工归纳项目卡片。

不猜项目：把 8600 条标题的高频词打出来，按词取样本标题，由人判断哪些是一次交付。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.paths import ROOT                                               # noqa: E402

INVENTORY = os.path.join(os.environ.get("USERPROFILE", ""), ".openviking", "key-inventory.md")

# 无信息量的词
STOP = set("""
the a an and or of for to in on with by from is are was were be been
fix bug data test add update remove change support use using new new-fix
md summary overview index readme untitled document doc docs readme
plan impl implementation implement refactor feat chore docs perf
and for the with from into after before when while this that these those
v1 v2 v3 v4 tmp temp bak
""".split())


def company_root_key() -> str:
    env = str(os.environ.get("OV_COMPANY_ROOT_KEY") or "").strip()
    if env:
        return env
    text = io.open(INVENTORY, encoding="utf-8").read()
    start = text.find("## 二、Root API Key")
    block = text[start:text.find("## 三、", start)]
    found = re.search(r"```\s*\n\s*([A-Za-z0-9_\-]{20,})\s*\n", block)
    if not found:
        raise SystemExit("解析不到公司 root key")
    return found.group(1).strip()


def tokens(text: str) -> list[str]:
    out = []
    for part in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", (text or "").lower()):
        if not part or part in STOP or part.isdigit():
            continue
        if part.isascii() and len(part) < 3:
            continue
        out.append(part)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--top", type=int, default=45)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()

    from dataclasses import replace

    os.environ["OV_ROOT_KEY"] = company_root_key()
    config = replace(load_config(),
                     server_url="https://intra-dev-openviking-memory.exexm.com",
                     account_id="default")
    client = OVClient(config)

    users = [str(u.get("user_id") or "") for u in client.users() if u.get("user_id")]
    items: list[dict] = []
    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if not uri:
                continue
            # 公司环境 list_memories 不返回 title，标题在 URI 末段
            name = uri.rsplit("/", 1)[-1]
            if name.endswith(".md"):
                name = name[:-3]
            items.append({"user": user, "uri": uri, "title": name,
                          "category": str(entry.get("category") or "")})
    print(f"抓到 {len(items)} 条\n")

    # 标题高频词
    counter: Counter = Counter()
    by_token: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        seen = set()
        for token in tokens(item["title"]):
            if token in seen:
                continue
            seen.add(token)
            counter[token] += 1
            if len(by_token[token]) < args.samples * 2:
                by_token[token].append(item)

    print(f"=== 标题高频词 Top{args.top}（数字=出现在多少条记忆里）===")
    for token, count in counter.most_common(args.top):
        print(f"  {token:28s} {count:5d}")

    print("\n=== 每个高频词的样本标题（判断是不是一次交付）===")
    for token, count in counter.most_common(24):
        print(f"\n--- {token}（{count} 条）")
        seen = set()
        shown = 0
        for item in by_token[token]:
            if item["title"] in seen:
                continue
            seen.add(item["title"])
            print(f"    [{item['category'][:4]:4s}] {item['title'][:72]}")
            shown += 1
            if shown >= args.samples:
                break

    out = ROOT / "data" / "company_titles.json"
    out.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n全部标题已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
