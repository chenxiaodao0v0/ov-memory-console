"""诊断：某个项目在全量判定里为什么候选太少。

只读：按项目查询串逐用户语义检索，统计命中数、分数分布、失败用户。
用法：python scripts/diag_project_candidates.py 星巴克
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from concurrent.futures import ThreadPoolExecutor                      # noqa: E402

from src.core.ovclient import OVClient, OVError, load_config           # noqa: E402
from src.domain.tenantmem.project_service import _search_query         # noqa: E402
from src.domain.tenantmem.projects import list_projects                # noqa: E402


def main() -> int:
    word = sys.argv[1] if len(sys.argv) > 1 else "星巴克"
    client = OVClient(load_config())
    key, _ = client.admin_key()
    projects = list_projects(client, key)
    chosen = [p for p in projects if word in str(p.get("name") or "")]
    if not chosen:
        print(f"没有名字含「{word}」的项目；现有项目：")
        for item in projects:
            print(f"  {item.get('project_id')}  {item.get('name')}  goal={item.get('goal')}")
        return 1

    users = [str(u.get("user_id") or "") for u in client.users()]
    users = [u for u in users if u]

    def probe(user: str, query: str):
        try:
            result = client.search(client.user_key(user), query, limit=50)
        except OVError as exc:
            return user, None, str(exc)[:60]
        scores = [float(h.get("score") or 0) for h in (result.get("hits") or [])
                  if str(h.get("kind") or "") == "memories"]
        return user, scores, ""

    for project in chosen:
        query = _search_query(project)
        print(f"\n项目 {project.get('project_id')} / {project.get('name')}")
        print(f"  goal: {project.get('goal')}")
        print(f"  检索串: {query[:120]}")
        rows = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            for row in pool.map(lambda user: probe(user, query), users):
                rows.append(row)
        failed = [r for r in rows if r[1] is None]
        ok = [r for r in rows if r[1] is not None]
        all_scores = [score for _, scores, _ in ok for score in scores]
        above = [score for score in all_scores if score >= 0.80]
        print(f"  用户 {len(ok)} 个（检索失败 {len(failed)} 个），命中合计 {len(all_scores)} 条")
        if all_scores:
            ordered = sorted(all_scores, reverse=True)
            print(f"  分数：max={ordered[0]:.3f} 中位={ordered[len(ordered) // 2]:.3f} "
                  f"min={ordered[-1]:.3f}")
            print(f"  ≥0.80 的命中：{len(above)} 条  ← 这些才是候选")
        for user, scores, _err in sorted(ok, key=lambda r: -len(r[1]))[:8]:
            top = max(scores) if scores else 0.0
            print(f"    {user}: {len(scores)} 条，最高 {top:.3f}")
        for user, _scores, err in failed[:5]:
            print(f"  [检索失败] {user}: {err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
