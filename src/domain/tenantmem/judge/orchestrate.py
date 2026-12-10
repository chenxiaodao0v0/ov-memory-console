"""项目判定引擎 · orchestrate（自 project_service.py 拆出）。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeout
from src.core.ovclient import OVClient, OVError
from typing import Any
import time
from src.domain.tenantmem.projects import list_projects
from src.domain.tenantmem.semantic import JevError
from src.domain.tenantmem.features import build_feature
from .models import JudgeReport
from .settings import JUDGE_LIMIT, JUDGE_MAX_SECONDS, JUDGE_WORKERS, MAX_CANDIDATES, SEARCH_PER_USER, _tenant_aliases, jev_settings, provider_or_error
from .search import collect_candidates
from .decide import decide_memory
from .landing import _store, _store_to_landing


def judge_project(client: OVClient, key: str, project_id: str, *,
                  limit: int | None = None, apply: bool = False,
                  offset: int = 0,
                  skip: set[str] | None = None) -> JudgeReport:
    """对一个项目跑完整判定；apply=True 时把判给本项目的记忆真正归入。

    limit=None 时取 config 的 jev.judge_limit（0 = 不限，判完所有候选）。

    `skip` 是**已判过的 URI 集合**（前端续判时回传）。这是续判的正确做法：
    没有它的话每轮都会重新挑同一批 top-N 再判一遍（实测两轮重叠 9/10 条，
    等于把同样的记忆判三十遍，`pending` 永远不降）。
    用 URI 而不是「第几条」做游标，是因为检索排序在轮次之间会轻微漂移，
    按下标会既重复判又跳过记忆。

    `offset` 保留作兜底（前端没回传 skip 时用），apply=True 时归零：
    写进项目的记忆会被 `_existing_sources` 去重，候选池自己会变短。
    单轮受 judge_max_seconds 时间预算约束，没判完的通过 report.pending
    告诉前端还剩多少，由前端分轮续判 —— 一个请求判几百条会被网关 504 掐断。
    """
    report = JudgeReport(project_id=project_id)
    started = time.time()

    projects = list_projects(client, key)
    target = next((p for p in projects if p.get("project_id") == project_id), None)
    if target is None:
        report.message = f"项目不存在：{project_id}"
        return report

    _, admin = client.admin_key()
    settings = jev_settings()
    backend = settings.get("judge_provider") or "genllm"

    # 只体检当前后端：用生成式大模型时不该再因为 Jev sidecar 没起而拒绝服务
    if backend == "genllm":
        from src.domain.tenantmem.semantic import genllm

        ok, detail = genllm.available()
        if not ok:
            report.message = f"判定模型不可用：{detail}"
            report.elapsed_ms = int((time.time() - started) * 1000)
            return report
        provider = None
        report.backend = f"genllm:{detail}"
    else:
        provider = provider_or_error()
        try:
            provider.health()
        except JevError as exc:
            report.message = f"判定服务不可用：{exc}"
            report.elapsed_ms = int((time.time() - started) * 1000)
            return report
        report.backend = "jev"

    tenants = _tenant_aliases()
    workers = max(1, int(settings.get("judge_workers") or JUDGE_WORKERS))
    budget = max(1, int(settings.get("judge_max_seconds") or JUDGE_MAX_SECONDS))
    per_user = int(settings.get("search_per_user") or SEARCH_PER_USER)
    # limit <= 0 表示不限制：候选有多少判多少（靠前端分轮续判，避免单请求超时）
    if limit is None:
        limit = int(settings.get("judge_limit", JUDGE_LIMIT))
    fetch_limit = limit if limit and limit > 0 else MAX_CANDIDATES
    stats: dict[str, Any] = {}
    pool = collect_candidates(
        client, key, target, limit=fetch_limit, per_user=per_user,
        min_score=float(settings.get("search_min_score") or 0), stats=stats)
    # 落盘模式靠去重自己推进（已归入的下一轮不会出现在池子里），游标要归零
    start = 0 if apply else max(0, int(offset or 0))
    if skip and not apply:
        skipped = {str(uri) for uri in skip}
        pool = [item for item in pool
                if str(item["entry"].get("uri") or "") not in skipped]
        start = 0
    candidates = pool[start:]

    def _judge_one(item: dict[str, Any]):
        uri = str(item["entry"].get("uri") or "")
        try:
            body = client.read_content(item["user"], uri)
        except OVError:
            return None
        item["body"] = body
        feature = build_feature(item["entry"], body)
        return item, feature, decide_memory(feature, projects, provider, settings, tenants)

    # 第一步：并发判定（纯计算 + 调模型，不写任何东西）
    judged: list[tuple[Any, Any, Any]] = []
    deadline = time.time() + budget
    # 不用 with：预算用完时不能等还在飞的调用收尾，否则实际耗时 = 预算 + 最慢一个调用，
    # 会顶穿网关超时（浏览器看到的是 HTML 错误页 → 「响应不是 JSON」）。
    pool_exec = ThreadPoolExecutor(max_workers=workers)
    futures = {pool_exec.submit(_judge_one, item): item for item in candidates}
    try:
        for future in as_completed(futures, timeout=max(0.0, deadline - time.time())):
            try:
                result = future.result()
                if result is not None:
                    judged.append(result)
            except JevError as exc:
                report.errors += 1
                report.message = f"判定中断：{exc}"
            except Exception as exc:                         # noqa: BLE001
                report.errors += 1
                report.message = f"判定异常：{type(exc).__name__}"
    except FuturesTimeout:
        pass
    finally:
        for future in futures:
            future.cancel()
        pool_exec.shutdown(wait=False, cancel_futures=True)
    report.pending = max(0, len(candidates) - len(judged))
    report.offset = start + len(judged)
    report.judged_uris = [str(row[0]["entry"].get("uri") or "") for row in judged]

    # 第二步：串行落盘。并发写会撞 ACL 锁（409 resource is busy），必须一条条来
    for item, feature, decision in judged:
        report.by_stage[decision.stage] = report.by_stage.get(decision.stage, 0) + 1
        if decision.jev_called:
            report.jev_calls += 1
        payload = decision.to_dict()
        if decision.landing_kind == "project" and decision.project_id == project_id:
            report.to_pull.append(payload)
            if apply and _store(client, key, project_id, item, feature, decision):
                report.wrote += 1
        elif decision.landing_kind == "project":
            report.others.append(payload)
        elif decision.landing_kind == "inbox":
            # 判不出项目但能定位客户：落收件箱，等人工归类
            report.labelled.append(payload)
            if apply and _store_to_landing(client, key, admin, item, feature, decision):
                report.wrote += 1
        else:
            report.rejected += 1

    report.judged = len(judged)
    report.filtered = int(stats.get("below_threshold") or 0)
    report.elapsed_ms = int((time.time() - started) * 1000)
    if not candidates:
        report.message = "没有找到可判定的候选记忆（语义检索没有命中任何内容）"
    elif report.pending:
        report.message = (f"本轮判 {report.judged} 条，还有 {report.pending} 条未判"
                          f"（单轮时间预算 {budget} 秒），继续判定即可")
    elif stats.get("below_threshold"):
        report.message = (f"已判 {report.judged} 条；另有 {stats['below_threshold']} 条"
                          f"相似度低于 {settings.get('search_min_score')} 未送判定"
                          f"（调低 search_min_score 可判到）")
    return report
