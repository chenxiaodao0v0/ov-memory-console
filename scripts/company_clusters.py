"""公司环境聚类：读样本理解项目，剩下的留作盲测。

对每个候选聚类：
    - 取前 N 条读正文，供我写卡片描述（训练）
    - 其余全部留作盲测样本（我不读内容）

    python scripts/company_clusters.py --samples 3
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.paths import ROOT                                               # noqa: E402

INVENTORY = os.path.join(os.environ.get("USERPROFILE", ""), ".openviking", "key-inventory.md")

# 候选聚类：按标题正则区分（优先级从上到下，一条只归一类）
CLUSTERS = [
    ("peil", r"peil|陪练"),
    ("team-console", r"team[-_]?console"),
    ("dsh", r"\bdsh\b|dsh[_-]|_dsh"),
    ("voice", r"voice"),
    ("file-service", r"exe[-_]?file[-_]?service|file_service|filemanager|file[-_]?manager"),
    ("virtual-model", r"virtual[-_]?model"),
]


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


def classify(title: str) -> str:
    for name, pattern in CLUSTERS:
        if re.search(pattern, title, re.I):
            return name
    return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=3, help="每类读几条正文")
    parser.add_argument("--chars", type=int, default=500, help="每条打印多少字")
    args = parser.parse_args()

    from dataclasses import replace

    os.environ["OV_ROOT_KEY"] = company_root_key()
    config = replace(load_config(),
                     server_url="https://intra-dev-openviking-memory.exexm.com",
                     account_id="default")
    client = OVClient(config)
    users = [str(u.get("user_id") or "") for u in client.users() if u.get("user_id")]

    groups: dict[str, list[dict]] = {}
    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if not uri:
                continue
            name = uri.rsplit("/", 1)[-1]
            if name.endswith(".md"):
                name = name[:-3]
            cluster = classify(name)
            if not cluster:
                continue
            groups.setdefault(cluster, []).append(
                {"user": user, "uri": uri, "title": name,
                 "category": str(entry.get("category") or "")})

    print(f"=== 聚类规模 ===")
    for name, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        print(f"  {name:16s} {len(items):4d} 条")
    print()

    train: dict[str, list[dict]] = {}
    for name, items in groups.items():
        print(f"\n{'=' * 78}\n【{name}】共 {len(items)} 条，读前 {args.samples} 条\n{'=' * 78}")
        chosen = items[:args.samples]
        train[name] = chosen
        for item in chosen:
            try:
                body = client.read_content(item["user"], item["uri"])
            except OVError as exc:
                print(f"  · {item['title'][:60]}  <读失败 {exc.status}>")
                continue
            text = re.sub(r"\s+", " ", body)
            print(f"\n  · {item['title'][:70]}")
            print(f"    [{item['category']}] {item['user']}")
            print(f"    {text[:args.chars]}")

    held: dict[str, list[dict]] = {}
    for name, items in groups.items():
        used = {t["uri"] for t in train.get(name, [])}
        held[name] = [i for i in items if i["uri"] not in used]
    print(f"\n=== 盲测可用样本（未读原文）===")
    for name, items in held.items():
        print(f"  {name:16s} {len(items):4d} 条")

    out = ROOT / "data" / "company_clusters.json"
    out.write_text(json.dumps({"train": train, "held": held},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n分组已保存 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
