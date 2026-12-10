"""判定任务：多轮续跑 + 进度上报到任务球。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest import mock                                             # noqa: E402

from src.domain.tenantmem import judge_job                            # noqa: E402
from src.domain.tenantmem.batch_judge import BatchJudgeReport         # noqa: E402


class FakeClient:
    def admin_key(self):
        return ("admin-key", "admin")


def report(**kwargs) -> BatchJudgeReport:
    data = BatchJudgeReport(**kwargs)
    data.judged_uris = kwargs.get("judged_uris", [])
    return data


class JudgeJobTests(unittest.TestCase):
    def test_rounds_continue_until_no_pending(self):
        parts = [
            report(judged=2, pending=3, queued=2, rejected=1, judged_uris=["u1", "u2"]),
            report(judged=3, pending=0, queued=3, judged_uris=["u3", "u4", "u5"]),
        ]
        calls = []

        def fake_judge(client, key, *, incremental, apply, skip):
            calls.append({"skip": set(skip), "incremental": incremental, "apply": apply})
            return parts[len(calls) - 1]

        with mock.patch.object(judge_job, "judge_all_projects", side_effect=fake_judge), \
             mock.patch.object(judge_job.jobs, "progress") as progress, \
             mock.patch.object(judge_job.jobs, "set_result") as set_result:
            result = judge_job.run_judge_job(FakeClient(), incremental=True, job_id="j1")

        self.assertEqual(len(calls), 2, "pending 没清零就要继续下一轮")
        self.assertEqual(calls[1]["skip"], {"u1", "u2"})
        self.assertTrue(all(c["apply"] is False for c in calls))
        self.assertEqual(result["judged"], 5)
        self.assertEqual(result["queued"], 5)
        self.assertTrue(any(call.kwargs.get("done") == 5 for call in progress.call_args_list),
                        "最后一轮要把已判条数报给任务球")
        set_result.assert_called_once()

    def test_stops_when_round_makes_no_progress(self):
        stalled = report(judged=0, pending=7, judged_uris=[])
        with mock.patch.object(judge_job, "judge_all_projects", return_value=stalled), \
             mock.patch.object(judge_job.jobs, "progress"), \
             mock.patch.object(judge_job.jobs, "set_result"):
            result = judge_job.run_judge_job(FakeClient(), incremental=False)

        self.assertEqual(result["judged"], 0)

    def test_job_starts_with_judge_kind(self):
        with mock.patch.object(judge_job.jobs, "start_task",
                               return_value={"id": "x", "kind": "judge"}) as start:
            judge_job.start_judge_job(FakeClient(), incremental=True)
        self.assertEqual(start.call_args.args[0], "judge")


if __name__ == "__main__":
    unittest.main()
