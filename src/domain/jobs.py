"""异步任务看板：把耗时的批量操作挪到后台，前端轮询进度。

背景：共享是逐条写的（单条约 1.36 秒），批量 20 条要 27 秒左右；同步接口会让
界面一直转圈、看不清进行到哪。改造后：
    POST 提交 → 立刻返回 job_id
    后台线程逐条执行，每条完成后更新进度
    GET 轮询 → 拿到 done/total、当前条目标题、失败明细

任务只放内存：控制台是单机工具，重启后丢历史可以接受；真要留痕有 audit.log。
"""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Callable

TZ = timezone(timedelta(hours=8))
# 已完成任务保留多久（秒），避免内存无限增长
KEEP_SECONDS = 600
# 最多保留多少个任务
MAX_JOBS = 50

_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}


def _now() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def _prune() -> None:
    """清掉过期与超量的任务（调用方需持锁）。"""
    now = time.time()
    expired = [key for key, job in _JOBS.items()
               if job["status"] in ("done", "failed")
               and now - job["finished_ts"] > KEEP_SECONDS]
    for key in expired:
        _JOBS.pop(key, None)
    if len(_JOBS) > MAX_JOBS:
        # 按创建时间丢最老的已完成任务
        finished = sorted(
            (key for key, job in _JOBS.items() if job["status"] in ("done", "failed")),
            key=lambda k: _JOBS[k]["started_ts"])
        for key in finished[:len(_JOBS) - MAX_JOBS]:
            _JOBS.pop(key, None)


def start(kind: str, label: str, items: list[str],
          worker: Callable[[str, Callable[[str, bool, str | None], None]], None],
          actor: str = "", job_id: str | None = None) -> dict[str, Any]:
    """创建并启动一个后台任务。

    kind   任务类型（share / revoke / publish …），前端据此显示文案
    label  人类可读的目标，例如「test（6 人）」
    items  逐条处理的标识（URI 或 share_id），用于进度分母与当前项提示
    worker 真正干活：签名 (item, report) -> None，
           report(item, ok, error) 由 worker 在每条完成后调用
    """
    # 允许调用方预先分配 id：生成类任务需要 worker 一开始就知道自己的 id 才能回写结果
    job_id = job_id or uuid.uuid4().hex
    job = {
        "id": job_id,
        "kind": kind,
        "label": label,
        "actor": actor,
        "total": len(items),
        "done": 0,
        "ok": 0,
        "failed": 0,
        "status": "running",          # running / done / failed
        "current": "",
        "errors": [],
        "started_at": _now(),
        "finished_at": None,
        # 单任务模式（如案例包生成）把产出挂这里，刷新后仍可取回
        "result": None,
        "started_ts": time.time(),
        "finished_ts": 0.0,
    }
    with _LOCK:
        _prune()
        _JOBS[job_id] = job

    def report(item: str, ok: bool, error: str | None) -> None:
        with _LOCK:
            current = _JOBS.get(job_id)
            if current is None:
                return
            current["done"] += 1
            if ok:
                current["ok"] += 1
            else:
                current["failed"] += 1
                if len(current["errors"]) < 20:
                    current["errors"].append({
                        "item": item.split("/")[-1] if "/" in item else item,
                        "error": (error or "")[:200],
                    })

    def run() -> None:
        try:
            for item in items:
                with _LOCK:
                    current = _JOBS.get(job_id)
                    if current is not None:
                        current["current"] = item.split("/")[-1] if "/" in item else item
                try:
                    worker(item, report)
                except Exception as exc:          # worker 单条出错不应中断整批
                    report(item, False, str(exc))
            with _LOCK:
                current = _JOBS.get(job_id)
                if current is not None:
                    current["status"] = "done"
                    current["current"] = ""
                    current["finished_at"] = _now()
                    current["finished_ts"] = time.time()
        except Exception as exc:
            with _LOCK:
                current = _JOBS.get(job_id)
                if current is not None:
                    current["status"] = "failed"
                    current["errors"].append({"item": "", "error": str(exc)[:200]})
                    current["finished_at"] = _now()
                    current["finished_ts"] = time.time()

    threading.Thread(target=run, daemon=True).start()
    return snapshot(job_id)


def progress(job_id: str, *, done: int | None = None, total: int | None = None,
             current: str | None = None) -> None:
    """手动推进进度（单任务模式用：任务自己知道走到第几步）。"""
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        if total is not None:
            job["total"] = max(1, int(total))
        if done is not None:
            job["done"] = max(0, int(done))
        if current is not None:
            job["current"] = str(current)[:80]


def start_task(kind: str, label: str, task: Callable[[str], None], *,
               actor: str = "", total: int = 4) -> dict[str, Any]:
    """启动一个**单任务**（不是逐条处理），worker 自己用 `progress()` 报进度。

    适合「调一次模型、分几步」的任务（如里程碑提炼），进度分母是阶段数而不是条目数。
    """
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id, "kind": kind, "label": label, "actor": actor,
        "total": max(1, int(total)), "done": 0, "ok": 0, "failed": 0,
        "status": "running", "current": "", "errors": [], "result": None,
        "started_at": _now(), "finished_at": None,
        "started_ts": time.time(), "finished_ts": 0.0,
    }
    with _LOCK:
        _prune()
        _JOBS[job_id] = job

    def run() -> None:
        try:
            task(job_id)
        except Exception as exc:                             # noqa: BLE001
            with _LOCK:
                current = _JOBS.get(job_id)
                if current is not None:
                    current["status"] = "failed"
                    current["errors"].append({"item": "", "error": str(exc)[:200]})
                    current["finished_at"] = _now()
                    current["finished_ts"] = time.time()
            return
        with _LOCK:
            current = _JOBS.get(job_id)
            if current is not None and current["status"] == "running":
                current["status"] = "done"
                current["done"] = current["total"]
                current["ok"] = current["total"]
                current["current"] = ""
                current["finished_at"] = _now()
                current["finished_ts"] = time.time()

    threading.Thread(target=run, daemon=True).start()
    return snapshot(job_id)


def set_result(job_id: str, result: Any) -> None:
    """给任务挂产出（生成类任务用）。完成后前端从快照里取。"""
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job["result"] = result


def snapshot(job_id: str) -> dict[str, Any] | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return None
        data = dict(job)
        data["errors"] = list(job["errors"])
        return data


def active() -> list[dict[str, Any]]:
    """未结束的任务（前端进入页面时恢复显示）。"""
    with _LOCK:
        return [dict(job, errors=list(job["errors"]))
                for job in _JOBS.values() if job["status"] == "running"]


def recent(limit: int = 10) -> list[dict[str, Any]]:
    with _LOCK:
        jobs = sorted(_JOBS.values(), key=lambda j: j["started_ts"], reverse=True)
        return [dict(job, errors=list(job["errors"])) for job in jobs[:limit]]
