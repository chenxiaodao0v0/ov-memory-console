"""任务悬浮球的数据源：单任务进度上报与快照。"""

import time
import unittest

from src.domain import jobs


def wait_done(job_id: str, timeout: float = 3.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        snap = jobs.snapshot(job_id)
        if snap and snap["status"] != "running":
            return snap
        time.sleep(0.01)
    raise AssertionError("任务没有在预期时间内结束")


class StartTaskTests(unittest.TestCase):
    def test_progress_and_done(self):
        import threading

        seen: list[tuple[int, int, str]] = []
        gate = threading.Event()

        def task(job_id: str) -> None:
            for step, name in enumerate(("一", "二", "三", "四"), start=1):
                jobs.progress(job_id, done=step, total=4, current=name)
                seen.append((step, 4, name))
            gate.wait(2)          # 停在这里，保证 start_task 返回时仍是 running

        snap = jobs.start_task("milestone", "p1", task, total=4)
        self.assertEqual(snap["status"], "running")
        self.assertEqual(snap["total"], 4)
        self.assertEqual(snap["kind"], "milestone")
        running = jobs.snapshot(snap["id"])
        self.assertEqual(running["done"], 4)
        self.assertEqual(running["current"], "四")
        gate.set()
        done = wait_done(snap["id"])
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["done"], 4)
        self.assertEqual(len(seen), 4)

    def test_task_failure_marks_failed(self):
        def task(job_id: str) -> None:
            jobs.progress(job_id, done=1, total=3, current="第二步")
            raise RuntimeError("模型调用失败")

        snap = jobs.start_task("milestone", "p2", task, total=3)
        done = wait_done(snap["id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("模型调用失败", done["errors"][0]["error"])

    def test_result_attached_to_snapshot(self):
        def task(job_id: str) -> None:
            jobs.set_result(job_id, {"milestones": [{"title": "x"}]})

        snap = jobs.start_task("milestone", "p3", task, total=2)
        done = wait_done(snap["id"])
        self.assertEqual(done["result"]["milestones"][0]["title"], "x")

    def test_progress_ignores_unknown_job(self):
        jobs.progress("no-such-job", done=1, total=2, current="x")   # 不应抛异常
        self.assertIsNone(jobs.snapshot("no-such-job"))

    def test_active_lists_running_jobs(self):
        import threading

        gate = threading.Event()

        def task(job_id: str) -> None:
            jobs.progress(job_id, done=0, total=2, current="等待")
            gate.wait(2)

        snap = jobs.start_task("milestone", "p4", task, total=2)
        self.assertIn(snap["id"], [job["id"] for job in jobs.active()])
        gate.set()
        wait_done(snap["id"])
        self.assertNotIn(snap["id"], [job["id"] for job in jobs.active()])


if __name__ == "__main__":
    unittest.main()
