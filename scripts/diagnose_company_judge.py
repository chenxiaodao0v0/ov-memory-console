"""诊断公司环境「判定只认出 1 条记忆」：是候选收集的问题，还是模型的问题。

不改任何数据，只读。步骤：
    1. 用 root key 取写入身份（Lisen_Zhang）的 user key
    2. 列出 resources/projects 下的项目卡片，取出待判定项目
    3. 复刻 collect_candidates 的逻辑，统计：
         - 扫描到第几条就撞上 SCAN_LIMIT
         - needles 命中了多少条
         - 命中的分布在哪些用户
    4. 对比「全量扫描」和「上限内扫描」的差距

    python scripts/diagnose_company_judge.py [--project <id>]
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.project_service import (                       # noqa: E402
    SCAN_LIMIT, _needles, _norm_source,
)

INVENTORY = os.path.join(os.environ.get("USERPROFILE", ""), ".openviking", "key-inventory.md")
SERVER = "https://intra-dev-openviking-memory.exexm.com"


def company_root_key() -> str:
    text = io.open(INVENTORY, encoding="utf-8").read()
    start = text.find("## 二、Root API Key")
    block = text[start:text.find("## 三、", start)]
    found = re.search(r"```\s*\n\s*([A-Za-z0-9_\-]{20,})\s*\n", block)
    if not found:
        raise SystemExit("解析不到公司 root key")
    return found.group(1).strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="", help="项目 ID，不填则列出全部")
    args = parser.parse_args()

    from dataclasses import replace

    os.environ["OV_ROOT_KEY"] = company_root_key()
    admin = OVClient(replace(load_config(), server_url=SERVER, account_id="default"))
    _, root_key = admin.admin_key()

    # 写入身份：日志里是 Lisen_Zhang
    # 共享区要用管理员身份的 key + read_uri 读（read_content 只能读用户自己的空间）
    writer_key, writer = admin.admin_key()
    user_key = writer_key
    print(f"  写入/读取身份: {writer}")

    print(f"=== resources/projects ===")
    projects: list[dict] = []
    try:
        nodes = admin.list_tree(user_key, "viking://resources/projects")
    except OVError as exc:
        print(f"  读不到：{exc.status} {exc.message[:60]}")
        nodes = []
    # list_tree 的 rel_path 是相对 resources/projects 的完整相对路径
    for node in nodes:
        if not isinstance(node, dict) or node.get("isDir"):
            continue
        rel = str(node.get("rel_path") or node.get("name") or "").replace("\\", "/")
        if not rel.endswith("_project.md"):
            continue
        uri = f"viking://resources/projects/{rel}"
        try:
            body = admin.read_uri(user_key, uri)
        except OVError:
            continue
        print(f"  [卡片] {rel}")
        projects.append({"file": rel, "uri": uri, "body": body})

    if not projects:
        print("  没有找到项目卡片")
        return 1

    # 解析卡片
    from src.domain.tenantmem.projects import parse_card

    parsed = []
    for item in projects:
        try:
            card = parse_card(item["body"])
        except Exception as exc:                             # noqa: BLE001
            print(f"  !! {item['file']} 解析失败 {type(exc).__name__}")
            continue
        target = dict(card)
        target["project_id"] = target.get("project_id") or item["file"].split("/")[0]
        parsed.append({**item, "project": target})

    print(f"\n=== 解析出 {len(parsed)} 张卡片 ===")
    for item in parsed:
        p = item["project"]
        print(f"  id={p.get('project_id')}  名称={p.get('name')}")
        print(f"    客户={p.get('customers')}  产品={p.get('products')}")
        print(f"    目标={(p.get('goal') or '')[:60]}")

    picked = [i for i in parsed if not args.project or i["project"].get("project_id") == args.project]
    if not picked:
        print(f"\n找不到项目 {args.project}")
        return 1

    # 盘点记忆池
    print(f"\n=== 记忆池盘点 ===")
    users = [str(u.get("user_id") or "").strip() for u in admin.users()]
    users = [u for u in users if u]
    print(f"  用户 {len(users)} 个，顺序：{users[:8]}{' …' if len(users) > 8 else ''}")
    per_user: dict[str, int] = {}
    all_entries: list[tuple[str, dict]] = []
    for user in users:
        try:
            entries = admin.list_memories(user)
        except OVError:
            continue
        per_user[user] = len(entries)
        for entry in entries:
            all_entries.append((user, entry))
    print(f"  记忆总量 {len(all_entries)} 条")
    print("  各用户条数：", dict(sorted(per_user.items(), key=lambda kv: -kv[1])[:10]))

    for item in picked:
        project = item["project"]
        needles = _needles(project)
        print(f"\n{'=' * 70}")
        print(f"项目 {project.get('project_id')} 的预筛关键词（needles）：{needles}")
        print("=" * 70)

        # 复刻 collect_candidates：按用户顺序扫，撞上限就停
        scanned = 0
        limited_hits: list[tuple[str, str]] = []
        full_hits: list[tuple[str, str]] = []
        hit_users: dict[str, int] = {}
        for user, entry in all_entries:
            uri = str(entry.get("uri") or "")
            if not uri:
                continue
            head = " ".join([str(entry.get("title") or ""), str(entry.get("name") or ""),
                             str(entry.get("summary") or ""), uri]).lower()
            matched = (not needles) or any(n.lower() in head for n in needles)
            if matched:
                full_hits.append((user, uri))
                hit_users[user] = hit_users.get(user, 0) + 1
                if scanned <= SCAN_LIMIT:
                    limited_hits.append((user, uri))
            scanned += 1

        print(f"  全量扫描：{len(all_entries)} 条中命中 {len(full_hits)} 条")
        print(f"  命中分布：{hit_users}")
        print(f"  SCAN_LIMIT={SCAN_LIMIT} 内：命中 {len(limited_hits)} 条")
        if len(full_hits) > len(limited_hits):
            print(f"  ⚠️ 有 {len(full_hits) - len(limited_hits)} 条命中被扫描上限挡掉了")

        print(f"\n  命中样本（前 10）：")
        for user, uri in full_hits[:10]:
            name = uri.rsplit("/", 1)[-1]
            print(f"    [{user}] {name[:60]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
