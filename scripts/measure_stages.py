"""测量：L1/L2/标签/丢弃 各阶段的实际占比，以及 Jev 的调用量。

目的：回答「Jev 的判断范围是不是被压得太窄」。
方法：建几个临时项目 → 抽真实记忆跑完整流水线 → 统计阶段分布 → 清理。

    python scripts/measure_stages.py --sample 40
"""

from __future__ import annotations

import argparse
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402
from src.domain.tenantmem.project_service import (
    _tenant_aliases, decide_memory, jev_settings, provider_or_error,
)
from src.domain.tenantmem.projects import (
    compile_project, delete_project, list_projects, load_project, save_project,
)

TEMP_PROJECTS = [
    {"project_id": "stage-probe-anta", "name": "安踏AI陪练一期",
     "goal": "12月前完成陪练功能上线，覆盖销售话术训练，涉及评分算法与话术库",
     "customers": ["安踏"], "products": ["AI陪练"]},
    {"project_id": "stage-probe-sbux", "name": "星巴克课程数据修复",
     "goal": "修复星巴克课程学习数据的重复计数、派生字段空值与可见性问题",
     "customers": ["星巴克"], "products": ["课程学习"]},
    {"project_id": "stage-probe-fuyao", "name": "福耀库存同步联调",
     "goal": "完成库存字段映射与增量同步联调，解决门店库存对账差异",
     "customers": ["福耀"], "products": ["库存同步"]},
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=40)
    parser.add_argument("--user", default="alice")
    parser.add_argument("--keep", action="store_true", help="保留临时项目")
    args = parser.parse_args()

    client = OVClient(load_config())
    key, _ = client.admin_key()
    settings = jev_settings()
    provider = provider_or_error()
    tenants = _tenant_aliases()

    created: list[str] = []
    for spec in TEMP_PROJECTS:
        if load_project(client, key, spec["project_id"]) is None:
            record = {**spec, "status": "active", "started_at": "2026-11-25",
                      "members": [{"user": "bob", "level": "read"}], "admin": "alice"}
            outcome = save_project(client, key, compile_project(record))
            if outcome and not outcome.error:
                created.append(spec["project_id"])

    try:
        projects = list_projects(client, key)
        entries = client.list_memories(args.user)
        random.seed(11)
        sample = random.sample(entries, min(args.sample, len(entries)))
        print(f"项目 {len(projects)} 个；抽样 {len(sample)} 条记忆\n")

        stages: dict[str, int] = {}
        landings: dict[str, int] = {}
        jev_calls = 0
        started = time.time()
        for entry in sample:
            try:
                body = client.read_content(args.user, entry["uri"])
            except OVError:
                continue
            feature = build_feature(entry, body)
            decision = decide_memory(feature, projects, provider, settings, tenants)
            stages[decision.stage] = stages.get(decision.stage, 0) + 1
            landings[decision.landing_kind] = landings.get(decision.landing_kind, 0) + 1
            if decision.jev_called:
                jev_calls += 1
        elapsed = time.time() - started

        total = sum(stages.values())
        print(f"=== 阶段分布（{total} 条，{elapsed:.1f}s）===")
        for stage in ("l1", "l2", "label", "none"):
            count = stages.get(stage, 0)
            print(f"  {stage:6s} {count:3d}  {count / max(total, 1):5.0%}")
        print("\n=== 落点分布 ===")
        for kind in ("project", "inbox", "product", "drop"):
            count = landings.get(kind, 0)
            print(f"  {kind:8s} {count:3d}  {count / max(total, 1):5.0%}")
        print(f"\nJev 调用 {jev_calls} 次（平均 {elapsed / max(jev_calls, 1):.2f}s/次）")
        print(f"L1 定案 {stages.get('l1', 0)} 条 → 省下 "
              f"{stages.get('l1', 0)} 次模型调用")
    finally:
        if not args.keep:
            for project_id in created:
                delete_project(client, key, project_id)
            if created:
                print(f"\n已清理临时项目：{', '.join(created)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
