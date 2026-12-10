"""诊断「判定没认出该认的记忆」：只看候选是怎么挑出来的，不调模型。

语义检索版。回答三个问题：
    1. 项目卡片解析出来是什么（名称/目标/客户/产品）
    2. 检索查询串是什么
    3. 逐用户检索各回多少条、合并去重后 top-N 是谁

    python scripts/diagnose_company_judge.py [--project <id>] [--per-user 50] [--top 20]
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.project_service import (                       # noqa: E402
    SEARCH_WORKERS, _search_query, _safe_search,
)
from src.domain.tenantmem.projects import list_projects                  # noqa: E402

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
    parser.add_argument("--project", default="", help="项目 ID，不填取第一个")
    parser.add_argument("--per-user", type=int, default=50)
    parser.add_argument("--top", type=int, default=20)
    args = parser.parse_args()

    from dataclasses import replace

    os.environ["OV_ROOT_KEY"] = company_root_key()
    client = OVClient(replace(load_config(), server_url=SERVER, account_id="default"))
    admin_key, writer = client.admin_key()
    print(f"身份 {writer}")

    projects = list_projects(client, admin_key)
    if not projects:
        print("没有项目")
        return 1
    print(f"项目 {len(projects)} 个：{[p['project_id'] for p in projects]}")
    target = next((p for p in projects if p["project_id"] == args.project), projects[0])

    print(f"\n=== 项目 {target['project_id']} ===")
    for field in ("name", "goal", "customers", "products", "memory_count"):
        print(f"  {field} = {target.get(field)!r}")
    query = _search_query(target)
    print(f"  检索查询串 = {query!r}")

    users = [str(u.get("user_id") or "").strip() for u in client.users()]
    users = [user for user in users if user]
    print(f"\n=== 逐用户语义检索（{len(users)} 个用户，并发 {SEARCH_WORKERS}）===")
    with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as pool_exec:
        batches = list(pool_exec.map(
            lambda user: _safe_search(client, user, query, args.per_user), users))

    best: dict[str, dict] = {}
    per_user_count: dict[str, int] = {}
    for user, batch in zip(users, batches):
        per_user_count[user] = len(batch)
        for hit in batch:
            current = best.get(hit["uri"])
            if current is None or hit["score"] > current["score"]:
                best[hit["uri"]] = hit
    total = sum(per_user_count.values())
    print(f"  各用户命中：{ {k: v for k, v in per_user_count.items() if v} }")
    print(f"  合计 {total} 条（含跨用户副本），去重后 {len(best)} 条")

    ranked = sorted(best.values(), key=lambda hit: hit["score"], reverse=True)
    print(f"\n=== top {args.top}（送判定的顺序）===")
    for hit in ranked[:args.top]:
        print(f"  {hit['score']:.3f} [{hit['user']:20s}] "
              f"{hit['uri'].rsplit('/', 1)[-1][:46]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
