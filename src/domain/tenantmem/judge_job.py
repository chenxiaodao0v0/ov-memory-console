"""把「批量判定」包成后台任务：进度进任务悬浮球，关页面也继续跑。

判定要分多轮（每轮受单次请求时间预算限制），原来由前端循环发请求 —— 切页就断，
球里也看不到。这里挪到服务端任务里，前端只负责 `trackJob` 拿进度。
判定只判不写：结论进 `project_decisions` 台账，归入另走 apply-pending。
"""

from __future__ import annotations

from typing import Any

from src.core.ovclient import OVClient
from src.domain import jobs
from src.domain.tenantmem.batch_judge import judge_all_projects

MAX_ROUNDS = 60


def _label(incremental: bool) -> str:
    return "项目记忆判定（增量）" if incremental else "项目记忆判定（全量）"


def run_judge_job(client: OVClient, *, incremental: bool, job_id: str = "") -> dict[str, Any]:
    """跑完整一次判定：多轮续跑，每轮把已判条数报到任务上。"""
    key, _ = client.admin_key()
    skip: set[str] = set()
    judged = queued = rejected = 0
    message = ""
    for round_no in range(1, MAX_ROUNDS + 1):
        if job_id:
            jobs.progress(job_id, current=f"第 {round_no} 轮：检索预筛 + 判定…",
                          done=judged, total=max(1, judged))
        part = judge_all_projects(client, key, incremental=incremental,
                                  apply=False, skip=skip)
        judged += part.judged
        queued += part.queued
        rejected += part.rejected
        message = part.message or message
        skip.update(part.judged_uris)
        if job_id:
            jobs.progress(job_id, done=judged,
                          total=max(1, judged + part.pending),
                          current=f"已判 {judged} 条")
        if not part.pending:
            break
        if not part.judged and not part.judged_uris:
            break
    result = {"judged": judged, "queued": queued, "rejected": rejected,
              "incremental": incremental, "message": message}
    if job_id:
        jobs.set_result(job_id, result)
    return result


def start_judge_job(client: OVClient, *, incremental: bool = True,
                    actor: str = "") -> dict[str, Any]:
    def task(job_id: str) -> None:
        run_judge_job(client, incremental=incremental, job_id=job_id)

    return jobs.start_task("judge", _label(incremental), task, actor=actor, total=1)


__all__ = ["run_judge_job", "start_judge_job"]
