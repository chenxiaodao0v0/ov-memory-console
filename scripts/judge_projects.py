"""批量判定项目的记忆归属 —— 定时调度入口。

一次执行 = 一次检索预筛（各项目并集）+ 每条记忆对全部项目卡片判一次。
分轮只为了不把单个 HTTP/进程长时间占住；本脚本会自己跑到 pending=0。

    # 先干跑看结果，不写任何文件
    python scripts/judge_projects.py --dry-run

    # 真正归入（定时任务用这个）
    python scripts/judge_projects.py --apply

    # 只判不归、只看前 50 条做抽查
    python scripts/judge_projects.py --dry-run --limit 50 --max-rounds 2

退出码：0 = 判完；1 = 模型/服务不可用或异常；2 = 达到轮数上限仍未判完（调度层需重跑）。
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem import incremental as inc                      # noqa: E402
from src.domain.tenantmem.batch_judge import judge_all_projects           # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="批量判定项目记忆归属")
    parser.add_argument("--apply", action="store_true",
                        help="真正写盘（默认只算不写）")
    parser.add_argument("--dry-run", action="store_true",
                        help="显式干跑（与默认行为一致，仅为可读性）")
    parser.add_argument("--limit", type=int, default=None,
                        help="每项目最多判多少条（默认取配置 judge_limit）")
    parser.add_argument("--min-score", type=float, default=None,
                        help="相似度下限（默认取配置 search_min_score）")
    parser.add_argument("--max-rounds", type=int, default=60,
                        help="最多跑多少轮（每轮受 judge_max_seconds 限制）")
    parser.add_argument("--quiet", action="store_true", help="只输出最终汇总")
    parser.add_argument("--incremental", action="store_true",
                        help="增量：只判上次之后新增/变更的记忆（定时任务用）")
    parser.add_argument("--full", action="store_true",
                        help="强制全量（忽略水位）")
    args = parser.parse_args()

    apply = bool(args.apply)
    watermark = inc.load_watermark()
    # 默认自动：没水位说明是首次，走全量；有水位就走增量（定时任务的常态）
    use_incremental = args.incremental or (bool(watermark) and not args.full)
    client = OVClient(load_config())
    key, writer = client.admin_key()
    if not args.quiet:
        mode = "增量" if use_incremental else "全量"
        print(f"[judge] 身份={writer} 模式={'写盘' if apply else '干跑'}"
              f"  判定={mode}" + (f"（水位 {watermark}）" if use_incremental else ""),
              flush=True)

    skip: set[str] = set()
    judged_total = 0
    wrote_total = 0
    rejected_total = 0
    filtered = 0
    per_project: dict[str, int] = {}
    started = time.time()

    for round_no in range(1, args.max_rounds + 1):
        try:
            report = judge_all_projects(client, key, limit=args.limit, apply=apply,
                                        skip=skip, min_score=args.min_score,
                                        incremental=use_incremental)
        except OVError as exc:
            print(f"[judge] 失败：{exc.status} {exc.message}", flush=True)
            return 1

        if report.errors and not report.judged:
            print(f"[judge] 失败：{report.message}", flush=True)
            return 1

        judged_total += report.judged
        wrote_total += report.wrote
        rejected_total += report.rejected
        filtered = max(filtered, report.filtered)
        for group in report.groups:
            count = len(group["to_pull"])
            per_project[group["project_id"]] = per_project.get(group["project_id"], 0) + count
        skip.update(report.judged_uris)

        if not args.quiet:
            print(f"[judge] 第 {round_no} 轮：判 {report.judged} 条、待续 {report.pending}、"
                  f"耗时 {report.elapsed_ms / 1000:.1f}s", flush=True)

        if not report.pending:
            break
        if not report.judged:
            print("[judge] 本轮一条都没判出来（模型可能不可用），退出", flush=True)
            return 1
    else:
        print(f"[judge] 达到轮数上限 {args.max_rounds}，仍未判完，请重跑", flush=True)
        return 2

    elapsed = time.time() - started
    print(f"[judge] 完成：判 {judged_total} 条、"
          f"{'归入 ' + str(wrote_total) + ' 条' if apply else '拒 ' + str(rejected_total) + ' 条'}"
          f"、耗时 {elapsed / 60:.1f} 分钟", flush=True)
    for project_id, count in sorted(per_project.items(), key=lambda kv: -kv[1]):
        print(f"[judge]   {project_id}: {count} 条", flush=True)
    if filtered:
        print(f"[judge] 另有各项目合计 {filtered} 条低于相似度下限未送判定", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
