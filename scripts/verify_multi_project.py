"""多项目 discriminate 验证：三张卡片一起判，看能不能分对。

做法（与生产路径一致）：
    1. 每个项目各跑一次语义检索，按 URI 取并集
    2. 每条记忆用 decide_memory 一次性比对**全部项目卡片**
    3. 输出矩阵：这条记忆被判给了谁、理由是什么

    python scripts/verify_multi_project.py [--top 90]
"""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402
from src.domain.tenantmem.project_service import (                       # noqa: E402
    JUDGE_WORKERS, _tenant_aliases, collect_candidates, decide_memory, jev_settings,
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
    parser.add_argument("--top", type=int, default=90, help="最多判多少条（0=不限制）")
    args = parser.parse_args()

    from dataclasses import replace

    os.environ["OV_ROOT_KEY"] = company_root_key()
    client = OVClient(replace(load_config(), server_url=SERVER, account_id="default"))
    admin_key, _ = client.admin_key()
    settings = jev_settings()
    tenants = _tenant_aliases()

    projects = list_projects(client, admin_key)
    print(f"项目 {len(projects)} 个：{[p['project_id'] for p in projects]}")
    for project in projects:
        print(f"  {project['project_id']:8s} {project.get('name')}")
    print()

    # 1) 每个项目各检索一次，取并集
    started = time.time()
    pool: dict[str, dict] = {}
    for project in projects:
        hits = collect_candidates(client, admin_key, project, limit=200, per_user=50)
        print(f"  {project['project_id']:8s} 检索到 {len(hits)} 条候选")
        for hit in hits:
            uri = hit["entry"]["uri"]
            current = pool.get(uri)
            if current is None or hit["score"] > current["score"]:
                pool[uri] = {**hit, "hit_by": {project["project_id"]}}
            else:
                current.setdefault("hit_by", set()).add(project["project_id"])
    print(f"\n并集 {len(pool)} 条（检索耗时 {time.time() - started:.1f}s）")

    ranked = sorted(pool.values(), key=lambda hit: hit["score"], reverse=True)
    picked = ranked if args.top <= 0 else ranked[:args.top]
    print(f"本次判定 {len(picked)} 条\n")

    # 2) 每条记忆一次性比对全部项目卡片
    def judge_one(item: dict) -> dict | None:
        uri = item["entry"]["uri"]
        try:
            body = client.read_content(item["user"], uri)
        except OVError:
            return None
        feature = build_feature(item["entry"], body)
        try:
            decision = decide_memory(feature, projects, None, settings, tenants)
        except Exception as exc:                             # noqa: BLE001
            return {"title": feature.title, "error": type(exc).__name__,
                    "hit_by": item.get("hit_by") or set()}
        return {"title": feature.title, "uri": uri, "score": item["score"],
                "hit_by": item.get("hit_by") or set(),
                "stage": decision.stage, "project_id": decision.project_id,
                "landing": decision.landing_kind,
                "reason": decision.reason, "p": decision.probability}

    started = time.time()
    with ThreadPoolExecutor(max_workers=JUDGE_WORKERS) as pool_exec:
        rows = [row for row in pool_exec.map(judge_one, picked) if row]
    elapsed = time.time() - started
    print(f"判定完成 {len(rows)} 条，耗时 {elapsed:.1f}s（{elapsed / max(len(rows), 1):.2f}s/条）\n")

    # 3) 结果
    decided = Counter()
    for row in rows:
        if row.get("error"):
            decided["error"] += 1
        elif row.get("project_id"):
            decided[row["project_id"]] += 1
        else:
            decided[f"none:{row.get('landing') or '-'}"] += 1
    print("=== 归属分布 ===")
    for name, count in decided.most_common():
        print(f"  {name:20s} {count:4d}")

    print("\n=== 被判到多个项目「都沾边」的情况（真正考验分辨力）===")
    multi = [r for r in rows if len(r.get("hit_by") or ()) > 1]
    print(f"  被 2 个以上项目同时检索命中：{len(multi)} 条")
    for row in multi[:14]:
        if row.get("error"):
            continue
        got = row.get("project_id") or f"none/{row.get('landing')}"
        print(f"    [{'+'.join(sorted(row['hit_by']))}] → **{got}**  {row['title'][:40]}")
        print(f"        {(row.get('reason') or '')[:76]}")

    print("\n=== 各项目最终归入的样本（前 6 条/项目）===")
    for project in projects:
        pid = project["project_id"]
        mine = [r for r in rows if r.get("project_id") == pid]
        print(f"\n  ● {pid}（{len(mine)} 条）")
        for row in mine[:6]:
            print(f"    ✓ {row['title'][:44]:46s} p={row.get('p', 0):.2f}")
            print(f"        {(row.get('reason') or '')[:74]}")

    print("\n=== 判 none 的样本（前 8）===")
    for row in [r for r in rows if not r.get("error") and not r.get("project_id")][:8]:
        print(f"  · {row['title'][:44]:46s} {row.get('reason', '')[:60]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
