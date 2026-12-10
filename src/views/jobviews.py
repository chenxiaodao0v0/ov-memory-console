"""把批量共享/撤销包装成后台任务，供前端轮询进度。

为什么需要：共享是逐条写的，单条约 1.36 秒。批量 20 条要 27 秒，同步接口会让
界面一直转圈、看不出进行到哪。这里改成「提交即返回 job_id，后台逐条执行」。

与 distill 的分段执行不同，这里的任务在服务端跑，**关掉页面也会继续完成**，
前端重新进入时通过 /api/jobs/active 恢复显示。
"""

from __future__ import annotations

from typing import Any

from src.domain import jobs
from src.core.ovclient import OVClient, OVError, audit


def _param(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name) or []
    return values[0].strip() if values else ""


def route_job_start(client: OVClient, query: dict[str, list[str]],
                    body: dict[str, Any] | None) -> dict[str, Any]:
    """启动一个批量任务。

    body:
        kind      share / revoke
        user      记忆所有者
        uris      要共享的记忆 URI（kind=share）
        share_ids 要撤销的 share_id（kind=revoke）
        team_id   已废弃：只支持全员共享区，传了直接 400
        policy    follow / freeze（可选）
    """
    payload = body or {}
    kind = str(payload.get("kind") or "share")

    # 判定是「单任务、多轮」，不走逐条 worker；进度由任务自己报
    if kind == "judge":
        from src.domain.tenantmem.judge_job import start_judge_job

        incremental = bool(payload.get("incremental", True))
        job = start_judge_job(client, incremental=incremental, actor="")
        audit(client.config.audit_log, {"action": "job_start", "kind": "judge",
                                        "incremental": incremental, "job_id": job["id"]})
        return job

    user = str(payload.get("user") or "").strip()
    if not user:
        raise OVError(400, "缺少参数 user")
    team_id = str(payload.get("team_id") or "").strip() or None
    if team_id:
        raise OVError(400, "已不再支持共享到团队空间，统一分享到全员共享区")
    policy = str(payload.get("policy") or "follow")

    if kind == "share":
        items = [str(x) for x in (payload.get("uris") or []) if str(x).strip()]
        if not items:
            raise OVError(400, "缺少 uris")
        label = _scope_label(client, team_id)

        def worker(item: str, report) -> None:
            try:
                service = client.share_service
                # 复用单条实现：批量接口内部也是逐条调用它，这里只是把
                # 「逐条」的进度暴露出来
                service._share_one(user, item, policy)
                report(item, True, None)
            except OVError as exc:
                report(item, False, exc.message)
            except Exception as exc:                  # noqa: BLE001
                report(item, False, str(exc))

    elif kind == "revoke":
        items = [str(x) for x in (payload.get("share_ids") or []) if str(x).strip()]
        if not items:
            raise OVError(400, "缺少 share_ids")
        label = "撤销共享"

        def worker(item: str, report) -> None:
            try:
                client.share_service.revoke(item, user)
                report(item, True, None)
            except OVError as exc:
                report(item, False, exc.message)
            except Exception as exc:                  # noqa: BLE001
                report(item, False, str(exc))
    else:
        raise OVError(400, f"不支持的任务类型: {kind}")

    job = jobs.start(kind, label, items, worker, actor=user)
    audit(client.config.audit_log, {"action": "job_start", "kind": kind,
                                    "user": user, "team_id": team_id,
                                    "count": len(items), "job_id": job["id"]})
    return job


def _scope_label(client: OVClient, team_id: str | None) -> str:
    if not team_id:
        return "全员共享区"
    team = client.team_service.store.get(team_id)
    return team.name if team is not None else "未知团队"


def route_job_get(client: OVClient, query: dict[str, list[str]],
                  body: dict[str, Any] | None) -> dict[str, Any]:
    job_id = _param(query, "id")
    if not job_id:
        raise OVError(400, "缺少参数 id")
    job = jobs.snapshot(job_id)
    if job is None:
        raise OVError(404, f"任务不存在或已过期: {job_id}")
    # 完成后补一条审计，便于事后追溯「谁在什么时候批量改了什么」
    return job


def route_job_active(client: OVClient, query: dict[str, list[str]],
                     body: dict[str, Any] | None) -> dict[str, Any]:
    """未结束的任务：前端刷新页面后据此恢复进度显示。"""
    return {"jobs": jobs.active()}


def route_job_recent(client: OVClient, query: dict[str, list[str]],
                     body: dict[str, Any] | None) -> dict[str, Any]:
    try:
        limit = int(_param(query, "limit") or 10)
    except ValueError:
        limit = 10
    return {"jobs": jobs.recent(max(1, min(limit, 50)))}
