"""批量判定：一次执行 = 一次检索预筛 + 每条记忆对全部项目卡片判一次。

**为什么要有这个模块**（按项目逐个判定不行）：

    旧的 `judge_project` 是「对项目 A 检索 → 判 A 的候选」，一条记忆同时像两个项目时
    会被判两遍，而且要靠 offset/skip 游标分批续判。手动点还凑合，定时调度根本没法用：
    一次任务到底跑完没有、哪条判过没判过，全散在客户端。

    批量版把所有项目放进一次执行：

        ① 每个项目各语义检索一次（查询串 = 该项目名称 + 目标），取并集
        ② 并集里每条记忆 **只判一次**，一次性比对**全部项目卡片**（互斥选一个或 none）
        ③ 按判定结果分发到各项目目录 / 收件箱 / 产品空间

    这样一次执行就是一个完整、幂等的收敛过程 —— 定时调度只要「跑到 pending=0」。

分批只为了 HTTP 不超时：`skip` 回传已判 URI，单轮有时间预算，多轮拼起来才是完整一次。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field
from typing import Any

from src.core import db
from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.collector import content_hash
from src.domain.tenantmem.features import build_feature
from src.domain.tenantmem.project_service import (
    JUDGE_LIMIT, JUDGE_MAX_SECONDS, JUDGE_WORKERS, MAX_CANDIDATES, MAX_PROJECTS,
    SEARCH_MIN_SCORE, SEARCH_PER_USER, SEARCH_WORKERS, _category_excluded,
    _existing_sources, _safe_search, _search_query, _store, _store_to_landing,
    _tenant_aliases, decide_memory, jev_settings,
)
from src.domain.tenantmem import decisions
from src.domain.tenantmem.projects import list_projects

SEARCH_ALL_LIMIT = 300   # 单项目并集上限的兜底（正常受 judge_limit 限制）


@dataclass
class BatchJudgeReport:
    """一次「批量判定」的执行结果，直接给前端渲染 / 给调度脚本收口。"""

    judged: int = 0
    pending: int = 0                 # 还有多少条没判（前端/调度脚本据此续跑）
    filtered: int = 0                # 低于相似度下限、本轮没送判定的条数
    rejected: int = 0                # 判了但不属于任何项目
    errors: int = 0
    wrote: int = 0
    by_stage: dict[str, int] = field(default_factory=dict)
    groups: list[dict[str, Any]] = field(default_factory=list)  # 每个项目：id/name/to_pull
    labelled: list[dict[str, Any]] = field(default_factory=list)  # 落收件箱/产品空间
    judged_uris: list[str] = field(default_factory=list)          # 续判用
    queued: int = 0                  # 本轮写入待归入台账的条数
    # 候选是怎么来的：命中/低于阈值/类别排除/被上限截断/检索失败，排查「候选太少」必看
    search_stats: dict[str, Any] = field(default_factory=dict)
    mode: str = ""                   # full / incremental(since=...)
    watermark: str = ""              # 本轮扫到的最大 modTime，成功后写回水位
    backend: str = ""
    elapsed_ms: int = 0
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "judged": self.judged,
            "pending": self.pending,
            "filtered": self.filtered,
            "rejected": self.rejected,
            "errors": self.errors,
            "wrote": self.wrote,
            "by_stage": self.by_stage,
            "groups": self.groups,
            "labelled": self.labelled[:20],
            "judged_uris": self.judged_uris,
            "queued": self.queued,
            "search_stats": self.search_stats,
            "mode": self.mode,
            "watermark": self.watermark,
            "backend": self.backend,
            "elapsed_ms": self.elapsed_ms,
            "message": self.message,
        }


def collect_all_candidates(client: OVClient, key: str, projects: list[dict[str, Any]],
                           *, per_user: int = SEARCH_PER_USER,
                           min_score: float = SEARCH_MIN_SCORE,
                           per_project: int = JUDGE_LIMIT,
                           exclude_categories: list[str] | None = None,
                           with_customers: bool = False,
                           stats: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """每个项目各检索一次，取并集。一条记忆只出现一次（分数取它在各项目里的最高分）。

    `per_project` 就是 `judge_limit` 的语义：**每个项目最多取多少条**。
    这样「每项目判前 150 条」的取舍在批量模式下依然成立。
    """
    hidden = list(exclude_categories or [])
    dropped = 0
    limit_per_project = per_project if per_project and per_project > 0 else SEARCH_ALL_LIMIT
    merged: dict[str, dict[str, Any]] = {}
    matched_total = 0
    below_total = 0

    for project in projects[:MAX_PROJECTS]:
        project_id = project.get("project_id")
        query = _search_query(project, with_customers=with_customers)
        try:
            users = [str(u.get("user_id") or u.get("id") or "").strip()
                     for u in client.users()]
        except OVError:
            return []
        users = [user for user in users if user]
        with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as pool_exec:
            batches = list(pool_exec.map(
                lambda user: _safe_search(client, user, query, per_user, stats),
                users))

        # 先把本项目的结果去重排序，再按 per_project 截断，最后并入全局并集
        own: dict[str, dict[str, Any]] = {}
        for batch in batches:
            for hit in batch:
                if _category_excluded(hit.get("entry") or {}, hidden):
                    dropped += 1
                    continue
                current = own.get(hit["uri"])
                if current is None or hit["score"] > current["score"]:
                    own[hit["uri"]] = hit
        matched_total += len(own)
        above = [hit for hit in own.values() if hit["score"] >= min_score]
        below_total += len(own) - len(above)
        above.sort(key=lambda hit: hit["score"], reverse=True)

        for hit in above[:limit_per_project]:
            existing = merged.get(hit["uri"])
            if existing is None:
                merged[hit["uri"]] = {**hit, "projects": {project_id}}
            else:
                existing.setdefault("projects", set()).add(project_id)
                if hit["score"] > existing["score"]:
                    existing["score"] = hit["score"]

    if stats is not None:
        stats["matched"] = matched_total
        stats["below_threshold"] = below_total
        stats["pool"] = len(merged)
        stats["category_dropped"] = dropped
    return sorted(merged.values(), key=lambda hit: hit["score"], reverse=True)


def judge_all_projects(client: OVClient, key: str, *,
                       limit: int | None = None,
                       per_user: int = SEARCH_PER_USER,
                       min_score: float | None = None,
                       apply: bool = False,
                       skip: set[str] | None = None,
                       max_seconds: int | None = None,
                       workers: int | None = None,
                       incremental: bool = False,
                       since: str | None = None) -> BatchJudgeReport:
    """跑一次批量判定。`skip` 传上一轮返回的 judged_uris 即可续跑。

    `incremental=True` 走**增量模式**：按记忆目录树的 modTime 水位挑「上次之后新增/变更」
    的记忆，不再做语义检索。定时任务该用这个 —— 一天新增往往只有几十条，
    全量跑一次要 8~14 分钟，绝大部分时间是白跑。
    `since` 显式指定水位（缺省读 data/judge_watermark.json）。
    """
    report = BatchJudgeReport()
    started = time.time()
    settings = jev_settings()

    backend = settings.get("judge_provider") or "genllm"
    if backend == "genllm":
        from src.domain.tenantmem.semantic import genllm

        ok, detail = genllm.available()
        if not ok:
            report.message = f"判定模型不可用：{detail}"
            return report
        provider = None
        report.backend = f"genllm:{detail}"
    else:
        from src.domain.tenantmem.project_service import provider_or_error
        from src.domain.tenantmem.semantic import JevError

        provider = provider_or_error()
        try:
            provider.health()
        except JevError as exc:
            report.message = f"判定服务不可用：{exc}"
            return report
        report.backend = "jev"

    projects = list_projects(client, key)
    if not projects:
        report.message = "还没有项目卡片，无需判定"
        return report

    workers = max(1, int(workers or settings.get("judge_workers") or JUDGE_WORKERS))
    budget = max(1, int(max_seconds or settings.get("judge_max_seconds") or JUDGE_MAX_SECONDS))
    per_project = limit if limit is not None else int(settings.get("judge_limit") or JUDGE_LIMIT)
    min_score = (float(min_score) if min_score is not None
                 else float(settings.get("search_min_score") or 0))

    stats: dict[str, Any] = {}
    excluded_categories = list(settings.get("exclude_categories") or [])
    report.mode = "full"
    report.watermark = ""

    # 增量 = **检索结果 ∩ 时间水位**，不是「拿全部新记忆去判」。
    # 实测公司环境每天新增 ~715 条过程型记忆，比检索出的 205 条候选还多 ——
    # 直接判新记忆反而更贵。检索负责「相关性」，水位负责「只处理上次之后的」。
    fresh: set[str] | None = None
    scan_stats: dict[str, Any] = {}
    if incremental:
        from src.domain.tenantmem import incremental as inc

        watermark = since if since is not None else inc.load_watermark()
        index, latest = inc.scan_memory_index(client, stats=scan_stats)
        report.watermark = latest
        report.mode = f"incremental(since={watermark or '首次'})"
        if watermark:
            fresh = {uri for uri, (_cat, mod) in index.items() if mod > watermark}
            if not fresh:
                # 没有新记忆就别浪费 15 秒做检索了
                report.message = f"没有新增记忆（水位 {watermark}），无需判定"
                report.elapsed_ms = int((time.time() - started) * 1000)
                # 判定不落盘时不推进水位：否则「待归入」的那批下一轮进不了候选
                if apply and latest:
                    inc.save_watermark(latest)
                return report

    pool = collect_all_candidates(
        client, key, projects, per_user=per_user, min_score=min_score,
        per_project=per_project, stats=stats,
        exclude_categories=excluded_categories,
        with_customers=bool(settings.get("search_with_customers")))

    if fresh is not None:
        before = len(pool)
        pool = [item for item in pool
                if str(item["entry"].get("uri") or "") in fresh]
        stats["not_new"] = before - len(pool)
        if not pool:
            report.message = (f"检索命中的候选里没有新增记忆"
                              f"（水位 {report.mode}）")
            report.elapsed_ms = int((time.time() - started) * 1000)
            if apply and report.watermark:
                inc.save_watermark(report.watermark)
            return report

    skipped = {str(uri) for uri in (skip or set())}
    if skipped:
        pool = [item for item in pool if str(item["entry"].get("uri") or "") not in skipped]

    # 增量判定跳过「已有待归入结论」的记忆（同一批反复判就是白烧模型）；
    # 全量是「重判」语义，pending 里的也要重新判，否则用户会看到候选莫名其妙只剩几条。
    already = decisions.pending_uris() if (incremental and db.configured()) else set()
    if already:
        before_pending = len(pool)
        pool = [item for item in pool
                if str(item["entry"].get("uri") or "") not in already]
        stats["skipped_pending"] = before_pending - len(pool)

    tenants = _tenant_aliases()
    groups: dict[str, dict[str, Any]] = {
        p["project_id"]: {"project_id": p["project_id"], "name": p.get("name") or "",
                          "to_pull": []}
        for p in projects
    }

    unreadable: list[str] = []

    def judge_one(item: dict[str, Any]):
        uri = str(item["entry"].get("uri") or "")
        try:
            body = client.read_content(item["user"], uri)
        except OVError:
            # 读不到正文（被删/改权限）就标记为跳过。当成 pending 的话
            # 每轮都会重试它、pending 永远降不到 0，任务永远收不了口。
            return ("unreadable", uri)
        # 必须写回 item：落盘时要拿它算 digest 和正文摘要。
        # 少了这行干跑（不写盘）看不出来，一 --apply 就 KeyError: 'body'。
        item["body"] = body
        feature = build_feature(item["entry"], body)
        decision = decide_memory(feature, projects, provider, settings, tenants)
        return ("ok", item, feature, decision)

    # 并发判定（只算不写），到点就停，剩下的下一轮继续
    done: list[tuple[Any, Any, Any]] = []
    pending_rows: list[dict[str, Any]] = []
    deadline = time.time() + budget
    pool_exec = ThreadPoolExecutor(max_workers=workers)
    futures = {pool_exec.submit(judge_one, item): item for item in pool}
    try:
        for future in as_completed(futures, timeout=max(0.0, deadline - time.time())):
            try:
                result = future.result()
                if result is None:
                    continue
                if result[0] == "unreadable":
                    unreadable.append(result[1])
                else:
                    done.append(result[1:])
            except Exception as exc:                         # noqa: BLE001
                report.errors += 1
                report.message = f"判定异常：{type(exc).__name__}"
    except FuturesTimeout:
        pass
    finally:
        for future in futures:
            future.cancel()
        pool_exec.shutdown(wait=False, cancel_futures=True)

    # 串行落盘：并发写会撞 ACL 锁
    _, admin = client.admin_key()
    for item, feature, decision in done:
        report.judged_uris.append(str(item["entry"].get("uri") or ""))
        report.by_stage[decision.stage] = report.by_stage.get(decision.stage, 0) + 1
        payload = decision.to_dict()
        landed = False
        if decision.landing_kind == "project" and decision.project_id:
            group = groups.get(decision.project_id)
            if group is not None:
                group["to_pull"].append(payload)
            if apply:
                landed = _store(client, key, decision.project_id, item, feature, decision)
                if landed:
                    report.wrote += 1
        elif decision.landing_kind in ("inbox", "product"):
            report.labelled.append(payload)
            if apply:
                landed = _store_to_landing(client, key, admin, item, feature, decision)
                if landed:
                    report.wrote += 1
        else:
            report.rejected += 1
            continue
        # 没落盘（判定模式，或写失败）→ 记进待归入台账，归入时按台账写，不再调模型
        if not landed:
            pending_rows.append(decisions.row_from_decision(
                decision, item["entry"], content_hash(item.get("body") or "")))

    # 读不到正文的也算「处理过」，否则 pending 永远差那几条
    report.judged_uris.extend(unreadable)
    report.judged = len(done)
    if pending_rows and db.configured():
        report.queued = decisions.upsert(pending_rows)
    report.pending = max(0, len(pool) - report.judged - len(unreadable))
    report.groups = [groups[p["project_id"]] for p in projects if p["project_id"] in groups]
    stats["judge_limit"] = per_project
    stats["min_score"] = min_score
    stats["per_user"] = per_user
    stats["projects"] = len(projects)
    report.search_stats = dict(stats)
    # 水位只在「本轮结果真的落盘了」时推进：只判定不归入、或写入有失败、
    # 或扫描不完整时都不推进 —— 否则这些「待归入」的记忆会被水位挡在候选之外。
    expected_writes = (sum(len(g["to_pull"]) for g in report.groups)
                       + len(report.labelled))
    write_failed = apply and report.wrote < expected_writes
    scan_failed = bool(scan_stats.get("failed_users"))
    if incremental and report.watermark and not report.pending \
            and apply and not write_failed and not scan_failed:
        from src.domain.tenantmem import incremental as inc

        inc.save_watermark(report.watermark)
    elif incremental and report.watermark and not report.pending:
        reasons = []
        if not apply:
            reasons.append("本轮只判定未归入")
        if write_failed:
            reasons.append(f"写入未全部成功（{report.wrote}/{expected_writes}）")
        if scan_failed:
            reasons.append(f"{scan_stats.get('failed_users')} 个用户记忆扫描失败")
        if reasons:
            report.message = "；".join(reasons) + "，水位未推进，下一轮仍会包含这些记忆"
    report.elapsed_ms = int((time.time() - started) * 1000)
    if report.pending:
        report.message = (f"本轮判 {report.judged} 条，还有 {report.pending} 条未判"
                          f"（单轮预算 {budget} 秒），继续即可")
    elif report.filtered:
        report.message = (f"已判 {report.judged} 条；另有各项目合计 {report.filtered} 条"
                          f"低于相似度 {min_score} 未送判定"
                          f"（调低 search_min_score 可判到）")
    return report


__all__ = ["BatchJudgeReport", "collect_all_candidates", "judge_all_projects"]
