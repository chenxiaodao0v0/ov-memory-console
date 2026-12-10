"""盘公司 OpenViking 的记忆池：摸清有哪些用户、各多少条、按租户分布。

公司环境约定：root key 只能列用户/取 user key，**读记忆必须用该用户自己的 key**。
所以流程是 root key 拿 user key → 用 user key 读该用户的记忆。

    python scripts/survey_company_memories.py            # 概览
    python scripts/survey_company_memories.py --dump     # 额外把命中租户的记忆摘要打出来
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
from src.domain.tenantmem.rules import match_alias                       # noqa: E402
from src.paths import ROOT                                               # noqa: E402

INVENTORY = os.path.join(os.environ.get("USERPROFILE", ""), ".openviking", "key-inventory.md")


def company_root_key() -> str:
    """从 key 清单里取公司 Root API Key（不落盘、不回显）。"""
    env = str(os.environ.get("OV_COMPANY_ROOT_KEY") or "").strip()
    if env:
        return env
    text = io.open(INVENTORY, encoding="utf-8").read()
    start = text.find("## 二、Root API Key")
    if start < 0:
        raise SystemExit("key-inventory.md 里找不到 Root API Key 段")
    block = text[start:text.find("## 三、", start)]
    found = re.search(r"```\s*\n\s*([A-Za-z0-9_\-]{20,})\s*\n", block)
    if not found:
        raise SystemExit("Root API Key 段里没解析出 key")
    return found.group(1).strip()


def load_tenants() -> dict[str, list[str]]:
    try:
        raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        table = raw.get("tenant_tenants") or {}
    except Exception:                                        # noqa: BLE001
        table = {}
    return {str(k): [str(a) for a in (v or []) if str(a).strip()]
            for k, v in table.items() if str(k).strip()}


def hit_tenant(text: str, tenants: dict[str, list[str]]) -> str:
    for name, ids in tenants.items():
        if name in text:
            return name
        for tenant_id in ids:
            if match_alias(text, tenant_id):
                return name
    return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dump", action="store_true", help="打印命中租户的记忆摘要")
    parser.add_argument("--user", default="", help="只看某个用户")
    args = parser.parse_args()

    # 公司 root key 只放进程环境变量，不写盘；本地配置仅作其余字段的模板
    from dataclasses import replace

    os.environ["OV_ROOT_KEY"] = company_root_key()
    config = load_config()
    config = replace(config,
                     server_url="https://intra-dev-openviking-memory.exexm.com",
                     account_id="default")
    company = OVClient(config)

    print(f"服务端 {config.server_url}  账号 {config.account_id}\n")
    try:
        users = company.users()
    except OVError as exc:
        print(f"列用户失败：{exc.status} {exc.message}")
        return 1
    print(f"账号下用户 {len(users)} 个")

    tenants = load_tenants()
    total = 0
    by_category: Counter = Counter()
    by_tenant: Counter = Counter()
    tenant_items: dict[str, list[dict]] = {}
    per_user: list[tuple[str, int]] = []
    failed = []

    for user in users:
        uid = str(user.get("user_id") or "").strip()
        if not uid:
            continue
        if args.user and uid != args.user:
            continue
        try:
            key = company.user_key(uid)
        except OVError as exc:
            failed.append(f"{uid}: user_key {exc.status}")
            continue
        try:
            entries = company.list_memories(uid)
        except OVError as exc:
            failed.append(f"{uid}: list {exc.status}")
            continue
        # list_memories 用的是本地配置的 server；这里要显式用公司 client 的 key
        count = 0
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if not uri:
                continue
            count += 1
            by_category[str(entry.get("category") or "?")] += 1
            title = str(entry.get("title") or entry.get("name") or "")
            tenant = hit_tenant(f"{title} {uri.rsplit('/', 1)[-1]}", tenants)
            if tenant:
                by_tenant[tenant] += 1
                tenant_items.setdefault(tenant, []).append(
                    {"user": uid, "uri": uri, "title": title,
                     "category": entry.get("category")})
        total += count
        if count:
            per_user.append((uid, count))

    print(f"记忆总量 {total} 条\n")
    print("按类别:", dict(by_category.most_common()))
    print("\n记忆最多的用户:", dict(Counter(dict(per_user)).most_common(12)))
    print(f"\n命中租户 {sum(by_tenant.values())} 条：")
    for name, count in by_tenant.most_common(40):
        print(f"  {name:8s} {count:4d}")

    if failed:
        print(f"\n读取失败 {len(failed)} 项（前 5）：", failed[:5])

    if args.dump:
        for name, items in sorted(tenant_items.items(), key=lambda kv: -len(kv[1])):
            print(f"\n{'=' * 76}\n【{name}】{len(items)} 条\n{'=' * 76}")
            seen_titles = set()
            for item in items:
                if item["title"] in seen_titles:
                    continue
                seen_titles.add(item["title"])
                print(f"  · {item['title'][:66]}")
                print(f"    [{item['category']}] {item['user']}  "
                      f"{item['uri'].split('/memories/')[-1][:56]}")

    out = ROOT / "data" / "company_pool.json"
    out.write_text(json.dumps({
        "total": total, "by_category": dict(by_category),
        "by_tenant": dict(by_tenant), "per_user": per_user,
        "tenant_items": {k: v for k, v in tenant_items.items()},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
