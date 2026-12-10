"""记忆提炼路由。

复用 OpenViking 原生 `compile --skill memory`：它用自身 ExtractLoop + MemoryUpdater
在目标记忆目录内整合经验，产出 add/update/delete。

边界（实测）：
- `to` 必须落在 `viking://user/<id>/memories/**`，resources 会被拒绝
- 文件过多（约 120+）时模型迭代耗尽，返回 parse_error

超量对策：用「记忆类型 + 修改时间窗」把范围收窄。时间窗只用于挑数量与写约束，
不复制文件（复制 38 篇实测要 66 秒，比提炼本身还贵）。
"""

from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from src.domain.distill_store import _split_uris as _split
from src.core.snapshot import take as take_snapshot, cleanup as cleanup_snapshot
from src.core.replacement import infer_replacements
from src.core.ovclient import OVClient, OVError, audit

HTTP_BAD_REQUEST = 400

# 提炼产出发布到团队的总开关。
# 现阶段只允许提炼结果留在自己的 user 目录下，不往团队 _distilled 写。
# 需要恢复时改成 True 即可（前端入口也会随之出现）。
DISTILL_PUBLISH_ENABLED = False

DISTILL_CATEGORIES = ("experiences", "cases", "events", "entities", "preferences")
# 不再拦截，只用于分段：单段超过这个规模就切成多段依次跑
DISTILL_CHUNK_SIZE = 120
# 指令里最多列多少个文件名（避免指令过长）
DISTILL_INSTRUCTION_FILE_CAP = 200
TZ = timezone(timedelta(hours=8))

# 时间窗预设：键 -> 天数（None 表示不限）
DISTILL_WINDOWS = {"all": None, "today": 1, "3d": 3, "7d": 7, "30d": 30, "custom": None,
                    "incremental": None}


def _require(value: str, field_name: str) -> str:
    if not value:
        raise OVError(HTTP_BAD_REQUEST, f"缺少参数 {field_name}")
    return value


def _parse_iso(text: str | None) -> datetime | None:
    if not text:
        return None
    raw = str(text).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=TZ)


def resolve_window(window: str, since: str | None, until: str | None,
                   baseline: datetime | None = None) -> tuple[datetime | None, datetime | None, str]:
    """把窗口选项解析成起止时间。返回 (since_dt, until_dt, 标签)。

    incremental 需要调用方先查到基线时间并传入 baseline。
    """
    now = datetime.now(TZ)
    if window == "incremental":
        if baseline is None:
            raise OVError(HTTP_BAD_REQUEST, "还没有成功的提炼记录，无法增量。请先选一个时间范围跑一次。")
        return baseline, None, f"增量（{baseline.strftime('%m-%d %H:%M')} 之后）"
    if window == "custom":
        return _parse_iso(since), _parse_iso(until), "自定义"
    days = DISTILL_WINDOWS.get(window)
    if days is None:
        return None, None, "不限"
    if window == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0), None, "今天"
    return now - timedelta(days=days), None, f"最近 {days} 天"


def list_category_files(client: OVClient, user: str, category: str) -> list[dict[str, Any]]:
    """列出某用户某个记忆类型下的文件（含修改时间）。

    必须用「该用户自己的 key」读：admin key 读不到别人的私有记忆，
    用 admin 会得到 Access denied，表现为预检永远是 0 条。
    list_memories 内部已按用户 key 取 fs/tree，这里直接复用。
    """
    try:
        items = client.list_memories(user, category)
    except OVError:
        return []
    return [{"uri": item.get("uri"), "mod_time": item.get("mod_time")} for item in items]


def filter_by_window(files: list[dict[str, Any]], since: datetime | None,
                     until: datetime | None) -> list[dict[str, Any]]:
    if since is None and until is None:
        return files
    out = []
    for item in files:
        stamp = _parse_iso(item.get("mod_time"))
        if stamp is None:
            continue
        if since is not None and stamp < since:
            continue
        if until is not None and stamp > until:
            continue
        out.append(item)
    return out


def count_by_category(client: OVClient, user: str) -> dict[str, Any]:
    counts: dict[str, int] = {}
    total = 0
    for category in DISTILL_CATEGORIES:
        n = len(list_category_files(client, user, category))
        counts[category] = n
        total += n
    return {"user": user, "counts": counts, "total": total,
            "chunk_size": DISTILL_CHUNK_SIZE}


def build_segments(files: list[dict[str, Any]], chunk: int = DISTILL_CHUNK_SIZE) -> list[dict[str, Any]]:
    """按修改时间升序把文件切成若干段，每段给一个时间区间。

    OpenViking 的 memory 模式一次处理太多文件会耗尽模型迭代预算而失败
    （实测 664 篇必挂）。与其拦着不让跑，不如切成多段依次提炼。
    """
    if len(files) <= chunk:
        return []
    ordered = sorted(files, key=lambda f: str(f.get("mod_time") or ""))
    segments: list[dict[str, Any]] = []
    for start in range(0, len(ordered), chunk):
        part = ordered[start:start + chunk]
        stamps = [str(f.get("mod_time") or "") for f in part if f.get("mod_time")]
        segments.append({
            "index": len(segments) + 1,
            "count": len(part),
            "since": min(stamps) if stamps else None,
            "until": max(stamps) if stamps else None,
        })
    return segments


def route_distill_preview(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """预检：各分类数量 + 指定时间窗内的数量。

    查询参数：user, category（可选）, window（all/today/3d/7d/30d/custom）, since, until
    """
    user = _require((query.get("user") or [""])[0], "user")
    data = count_by_category(client, user)
    category = (query.get("category") or [""])[0] or None
    window = (query.get("window") or ["today"])[0]
    store = getattr(client, "distill_store", None)
    baseline = None
    baseline_info = None
    if window == "incremental" and store is not None and category:
        last = store.last_completed(user, category)
        if last is not None:
            baseline = _parse_iso(last.finished_at or last.created_at)
            baseline_info = {"at": last.finished_at or last.created_at,
                             "outputs": len(_split(last.output_uris))}

    selected = 0
    excluded = 0
    if category and category in DISTILL_CATEGORIES:
        files = list_category_files(client, user, category)
        if window == "incremental" and store is not None:
            produced = store.all_output_uris(user, category)
            kept = [f for f in files if f.get("uri") not in produced]
            excluded = len(files) - len(kept)
            files = kept
        try:
            since_dt, until_dt, label = resolve_window(
                window, (query.get("since") or [None])[0], (query.get("until") or [None])[0], baseline)
        except OVError as exc:
            return {**data, "category": category, "window": window,
                    "window_label": "增量", "selected": 0, "over_limit": False,
                    "need_baseline": True, "baseline": None,
                    "publish_enabled": DISTILL_PUBLISH_ENABLED,
                    "message": exc.message, "excluded": excluded}
        files = filter_by_window(files, since_dt, until_dt)
        selected = len(files)
        segments = build_segments(files)
        data_extra = {"baseline": baseline_info, "excluded": excluded}
    else:
        since_dt, until_dt, label = resolve_window(
            window, (query.get("since") or [None])[0], (query.get("until") or [None])[0], baseline)
        data_extra = {}

    return {
        **data,
        **data_extra,
        "category": category,
        "window": window,
        "window_label": label,
        "since": since_dt.isoformat(timespec="minutes") if since_dt else None,
        "until": until_dt.isoformat(timespec="minutes") if until_dt else None,
        "selected": selected,
        "chunk_size": DISTILL_CHUNK_SIZE,
        "segments": segments if category else [],
        "over_limit": False,
        "need_baseline": False,
        # 团队发布开关：False 时前端不显示「产出发布到」
        "publish_enabled": DISTILL_PUBLISH_ENABLED,
    }


def route_distill(client: OVClient, query: dict[str, list[str]],
                  body: dict[str, Any] | None) -> dict[str, Any]:
    """触发提炼。

    body {user, category, window, since?, until?, instruction?}
    会改写该用户私有记忆，必须由使用者显式确认后调用。
    """
    payload = body or {}
    user = _require(str(payload.get("user") or ""), "user")
    category = str(payload.get("category") or "")
    if category not in DISTILL_CATEGORIES:
        raise OVError(HTTP_BAD_REQUEST, f"category 必须是 {DISTILL_CATEGORIES} 之一")

    window = str(payload.get("window") or "today")
    store = getattr(client, "distill_store", None)
    baseline = None
    if window == "incremental":
        last = store.last_completed(user, category) if store is not None else None
        if last is None:
            raise OVError(HTTP_BAD_REQUEST, "还没有成功的提炼记录，无法增量。请先选一个时间范围跑一次。")
        baseline = _parse_iso(last.finished_at or last.created_at)

    since_dt, until_dt, label = resolve_window(
        window, payload.get("since"), payload.get("until"), baseline)

    all_files = list_category_files(client, user, category)
    if store is not None:
        produced = store.all_output_uris(user, category)
        all_files = [f for f in all_files if f.get("uri") not in produced]
    files = filter_by_window(all_files, since_dt, until_dt)
    if not files:
        raise OVError(HTTP_BAD_REQUEST, f"{label}内没有 {category} 记忆，请放宽时间范围。")
    # 不再按条数拦截：超量交给分段处理（前端按 segments 依次调用）

    target = f"viking://user/{user}/memories/{category}"
    base_instruction = str(payload.get("instruction") or "").strip()
    # 把时间约束写进指令：物理上仍在原目录，靠指令引导模型聚焦
    names = [str(f.get("uri") or "").split("/")[-1] for f in files][:DISTILL_INSTRUCTION_FILE_CAP]
    listed = "\n".join(f"- {n}" for n in names)
    more = "" if len(files) <= DISTILL_INSTRUCTION_FILE_CAP else f"\n（其余 {len(files) - DISTILL_INSTRUCTION_FILE_CAP} 个略）"
    # 范围约束：允许「按需补读几个明确相关的文件」，但禁止把整个目录扫一遍。
    # 目录里可能有几百篇，全量读取会白烧大量 token，而多数文件与本次无关。
    scope_hint = (
        f"本次整合范围：{label}内的 {len(files)} 个文件。\n"
        f"{listed}{more}\n"
        "读取规则：\n"
        "1. 以上文件是本轮要处理的对象，请逐个 read 后再决定合并/改写/删除。\n"
        "2. 允许为核对某个事实补读少量确实相关的其它文件，但累计不得超过 10 个；\n"
        "   补读的文件不得修改，也不要因为它的存在而扩大整合范围。\n"
        "3. 严禁把整个目录遍历或批量读取。若发现自己要读的文件数超过上述清单，\n"
        "   立即停止，只处理清单内的文件。\n"
        "4. 清单外的文件一律不要修改、不要删除。"
    )
    # 冲突处理：不裁决、不融合、不二选一。两条经验结论相反时保留双方并各自标注，
    # 让人在检索时能看到「这里存在分歧」，而不是被静默喂一个结论。
    conflict_hint = (
        "冲突处理规则（优先级高于合并）：\n"
        "1. 如果发现两条记忆对同一问题给出相反或互斥的结论，不要合并、不要二选一、\n"
        "   不要融合成一个折中说法——那样会丢掉其中一方的信息。\n"
        "2. 保留两条记忆各自独立，并在这两条的正文末尾各加一节：\n"
        "   ## 冲突记录\n"
        "   - 与之冲突的条目：<对方条目的记忆名称>\n"
        "   - 本条结论的适用前提：<什么条件下本条成立>\n"
        "   - 对方结论的适用前提：<什么条件下对方成立>\n"
        "3. 适用前提写不清时，直接写「前提未明确，需人工确认」，不要自己编造条件。\n"
        "4. 仅当两条记忆讲的是不同对象、不同场景时才算「不冲突」，不要求你判断谁对谁错。"
    )
    # 同一身份的判定口径。实测误删的根因是「主题相近」被当成「同一身份」：
    # 「单文件索引生命周期实测」和「索引操作实测」讲的是不同维度，被合并后
    # 生命周期那篇独有的事实就没了。这里按官方 MEMORY_MERGE_POLICY 的口径
    # 明确列出「什么算同一身份、什么不算」，并规定删除的门槛。
    identity_hint = (
        "同一身份判定（优先级高于整合偏好，也高于下面的用户指令）：\n"
        "1. 「同一身份」= 指向同一个对象 / 同一件事 / 同一个规范条目。\n"
        "   主题相近、都用同一套技术、同一个项目，都**不等于**同一身份。\n"
        "2. 以下情形一律保持独立，不要合并、不要删除：\n"
        "   - 同一主题下的不同维度：如「生命周期时序」与「操作方法」\n"
        "   - 同一技术的不同层次：如「原理」与「配置」与「排错」\n"
        "   - 同一场景的不同阶段：如「方案选型」与「落地实施」\n"
        "   - 结论相近但适用前提不同的两条\n"
        "3. 删除门槛：只有在确认被删条目的每一条实质事实，都已经在某个存活条目里\n"
        "   有一份对应的表述（而不是「大概意思差不多」）时，才允许删除。\n"
        "   拿不准就保留，保留的代价远小于丢掉一条验证过的结论。\n"
        "4. 如果一篇里既有可并入的部分、又有独有内容，不要整篇删除，\n"
        "   应改写它并把独有内容保留在原条目中。"
    )
    instruction = "\n\n".join(
        x for x in (identity_hint, base_instruction, scope_hint, conflict_hint) if x)

    if store is not None:
        existing = store.last_run_within(user, category, minutes=10)
        if existing is not None:
            raise OVError(
                409,
                f"你在 10 分钟内已对 {category} 发起过提炼（任务 {existing.task_id or existing.run_id}），请等它结束。",
            )

    # 提炼前留快照：删除不可逆，没快照就无法判断「被删的内容去了哪」。
    # 并发读取，几百篇约 1-2 秒；本轮无删除时会被清掉。
    snap = take_snapshot(client, user, category, [str(f.get("uri") or "") for f in files])
    audit(client.config.audit_log, {"action": "distill_snapshot", "user": user,
                                    "category": category, "saved": snap["saved"],
                                    "failed": snap["failed"], "dir": snap["snapshot_id"]})

    accepted = client.compile_memory(client.user_key(user), target, instruction)
    task_id = accepted.get("task_id")
    if store is not None:
        # 只存用户自己填的指令：系统追加的文件清单很长，存了只会让记录难读
        store.create(user_id=user, category=category,
                     since=since_dt.isoformat(timespec="minutes") if since_dt else None,
                     until=until_dt.isoformat(timespec="minutes") if until_dt else None,
                     file_count=len(files), task_id=task_id,
                     instruction=base_instruction or None,
                     # 记下本次允许触碰的清单，事后可比对是否越界
                     scope_uris=[str(f.get("uri") or "") for f in files],
                     snapshot_dir=snap["snapshot_dir"])
    audit(client.config.audit_log, {"action": "distill", "user": user, "target": target,
                                    "actor": str(payload.get("actor") or user),
                                    "window": window, "files": len(files), "task_id": task_id})
    return {"target": target, "category": category, "window": window,
            "window_label": label, "file_count": len(files), **accepted}


def explain_error(raw: str | None) -> str | None:
    """把 OpenViking 的内部错误翻成用户能照做的提示。"""
    if not raw:
        return None
    text = str(raw)
    if "parse_error" in text or "could not be parsed as operations" in text:
        return ("本次记忆条目太多，模型没能在限定轮次内完成整理。"
                "建议减少范围后重试：选更短的时间范围、换更小的分类，或等待系统分段处理。")
    if "no context record" in text:
        return "目录索引尚未就绪，请稍后重试。"
    if "lock acquire timed out" in text or "ResourceBusyError" in text:
        return "服务端正忙（路径锁冲突），请稍后重试。"
    return text


def route_distill_status(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """查提炼任务进度，并把结果落到台账。"""
    user = _require((query.get("user") or [""])[0], "user")
    task_id = _require((query.get("task_id") or [""])[0], "task_id")
    task = client.get_task(client.user_key(user), task_id)
    status = task.get("status")
    result = task.get("result") or {}
    error = task.get("error")

    store = getattr(client, "distill_store", None)
    if store is not None and status in ("completed", "failed", "cancelled"):
        run = store.find_by_task(task_id)
        if run is not None and run.status in ("pending", "running"):
            store.finish(
                run.run_id,
                status="completed" if status == "completed" else "failed",
                adds=len(result.get("adds") or []),
                updates=len(result.get("updates") or []),
                deletes=len(result.get("deletes") or []),
                error=error,
                added_uris=result.get("adds") or [],
                updated_uris=result.get("updates") or [],
                deleted_uris=result.get("deletes") or [],
            )
            _record_divergence(client, user, run, result)
            from src.core.replacement import handle_deletions
            handle_deletions(client, user, run, result)
            out_of_scope = _out_of_scope(result, run)
            if out_of_scope:
                # 只记录不阻断：清单外改动可能是合理的「补读后顺带修正」，
                # 但用户需要知道发生了，否则时间窗语义形同虚设。
                audit(client.config.audit_log,
                      {"action": "distill_out_of_scope", "user": user,
                       "category": run.category, "run_id": run.run_id,
                       "count": len(out_of_scope),
                       "uris": out_of_scope[:20]})
            _autorepair_links(client, user, result)

    return {
        "task_id": task_id,
        "status": status,
        "stage": task.get("stage"),
        "processing_seconds": task.get("processing_seconds"),
        "error": error,
        "friendly_error": explain_error(error),
        "result": result,
    }


def _task_end_time(task: dict[str, Any]) -> str | None:
    """把任务的 updated_at（epoch 秒）转成本地 ISO 时间，作为真实结束时间。"""
    stamp = task.get("updated_at") or task.get("finished_at")
    if not isinstance(stamp, (int, float)):
        return None
    return datetime.fromtimestamp(stamp, TZ).isoformat(timespec="seconds")


def reconcile_pending(client: OVClient, minutes: int = 3) -> int:
    """把「任务已结束但账本还在 pending」的记录补完。

    账本只在 /api/distill/status 被调用时更新；用户关掉页面后没人轮询，
    记录就永远停在 pending。这里主动回查一次任务状态。
    """
    store = getattr(client, "distill_store", None)
    if store is None:
        return 0
    fixed = 0
    for item in store.stale_pending(minutes):
        try:
            task = client.get_task(client.user_key(item["user_id"]), item["task_id"])
        except OVError:
            continue
        status = task.get("status")
        if status not in ("completed", "failed", "cancelled"):
            continue
        result = task.get("result") or {}
        store.finish(
            item["run_id"],
            status="completed" if status == "completed" else "failed",
            adds=len(result.get("adds") or []),
            updates=len(result.get("updates") or []),
            deletes=len(result.get("deletes") or []),
            error=task.get("error"),
            added_uris=result.get("adds") or [],
            updated_uris=result.get("updates") or [],
            deleted_uris=result.get("deletes") or [],
            finished_at=_task_end_time(task),
        )
        _autorepair_links(client, item["user_id"], result)
        fixed += 1
    return fixed


def _record_divergence(client: OVClient, user: str, run: Any,
                       result: dict[str, Any]) -> None:
    """把本次产出里带「## 冲突记录」的条目登记进台账。

    改动数通常是个位数，只读这几篇即可；比事后扫全库（几百篇 × 200ms）快得多。
    """
    store = getattr(client, "distill_store", None)
    if store is None:
        return
    touched = list(dict.fromkeys(
        list(result.get("adds") or []) + list(result.get("updates") or [])))
    if not touched:
        return
    found: list[str] = []
    for uri in touched:
        try:
            text = client.read_content(user, uri)
        except OVError:
            continue
        if "## 冲突记录" in (text or ""):
            found.append(uri)
    if found:
        store.mark_divergence(run.run_id, found)
        audit(client.config.audit_log,
              {"action": "distill_divergence", "user": user, "run_id": run.run_id,
               "count": len(found), "uris": found})


def _out_of_scope(result: dict[str, Any], run: Any) -> list[str]:
    """找出本次改动了、但不在允许清单里的 URI。

    compile 无法按时间过滤（接口只认目录），我们靠指令约束范围；
    这里做事后取证：若模型真去动了清单外的文件，能被发现。
    """
    allowed = set(getattr(run, "scope_uris", None) and
                  __import__("json").loads(run.scope_uris or "[]") or [])
    if not allowed:
        return []
    touched = list(result.get("adds") or []) + list(result.get("updates") or []) \
        + list(result.get("deletes") or [])
    return sorted({u for u in touched if u and u not in allowed})


def _autorepair_links(client: OVClient, user: str, result: dict[str, Any]) -> None:
    """提炼写完就修链接：把指向「本轮被删文件」的引用改到「本轮新增文件」。

    必须在后台线程跑：一次要读上干篇文档，阻塞住前端轮询会让人以为任务卡死。
    """
    from src.core.linkfix import build_mapping, repair

    mapping = build_mapping(result.get("deletes") or [], result.get("adds") or [])
    if not mapping:
        return

    def work() -> None:
        try:
            repair(client, user, mapping, dry_run=False)
        except Exception:            # 修复失败不能影响提炼结果记录
            pass

    threading.Thread(target=work, daemon=True).start()


def route_distill_history(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """查提炼台账。普通成员只能看自己的。"""
    user = (query.get("user") or [""])[0] or None
    limit = int((query.get("limit") or ["20"])[0])
    store = getattr(client, "distill_store", None)
    if store is None:
        return {"runs": []}
    return {"runs": [r.to_dict() for r in store.recent(user, limit)]}


def route_distill_outputs(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """返回某用户历史上被提炼产出（新增/更新）过的所有 URI。

    界面用它给记忆条目打「已提炼」标识——不改文件内容，
    因为 front-matter 由 memory schema 控制，强插字段会被校验拒绝。
    """
    user = _require((query.get("user") or [""])[0], "user")
    store = getattr(client, "distill_store", None)
    if store is None:
        return {"user": user, "uris": []}
    added, updated = store.all_uris_by_kind(user)
    return {"user": user,
            "added": sorted(added),
            "updated": sorted(updated),
            "uris": sorted(added | updated)}


def route_distill_publish(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """把提炼产出复制到团队共用目录 team-memory/<team>/_distilled/。

    为什么是复制而不是直接生成：memory 模式只能作用于 user/<id>/memories/**，
    团队目录不被接受，所以先落在个人记忆里，再复制一份进团队。

    只发布「新增的整合文档」（adds）：updates 是被改写的原始记忆，
    复制过去只是噪音。

    注意：当前 DISTILL_PUBLISH_ENABLED=False，本接口直接拒绝。
    """
    if not DISTILL_PUBLISH_ENABLED:
        raise OVError(HTTP_BAD_REQUEST,
                      "团队发布功能已禁用：提炼结果只保留在个人记忆目录下。")
    payload = body or {}
    user = _require(str(payload.get("user") or ""), "user")
    team_id = _require(str(payload.get("team_id") or ""), "team_id")
    uris = [str(u) for u in (payload.get("uris") or []) if str(u).strip()]
    if not uris:
        return {"published": [], "skipped": [], "team_uri": None}

    team = client.team_service.store.get(team_id)
    if team is None:
        raise OVError(HTTP_BAD_REQUEST, f"团队不存在: {team_id}")
    # 目标成员必须是该团队成员，否则等于替外人往团队里塞内容
    member_ids = {m["user_id"] for m in client.team_service.store.members(team_id)}
    if user not in member_ids:
        raise OVError(403, f"{user} 不是团队「{team.name}」的成员，不能把 TA 的产出放进该团队。")

    target_dir = client.team_service.ensure_distilled_dir(team_id)
    user_key = client.user_key(user)
    admin_key, _ = client.admin_key()
    existing = {
        node["uri"].split("/")[-1]
        for node in client.list_tree(admin_key, target_dir)
        if not node.get("isDir")
    }

    published: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    for uri in uris:
        name = uri.split("/")[-1]
        try:
            content = client.read_uri(user_key, uri, raw=True)
        except OVError as exc:
            skipped.append({"uri": uri, "reason": exc.message})
            continue
        final = _unique_name(name, existing)
        dest = f"{target_dir}/{final}"
        try:
            client.write_text(admin_key, dest, content)
        except OVError as exc:
            skipped.append({"uri": uri, "reason": exc.message})
            continue
        existing.add(final)
        _record_publish(client, user, team_id, category_of_uri(uri), uri, dest, content)
        published.append({"src": uri, "dest": dest})

    task_id = str(payload.get("task_id") or "").strip()
    store = getattr(client, "distill_store", None)
    if task_id and store is not None and published:
        run = store.find_by_task(task_id)
        if run is not None:
            store.mark_published(run.run_id, team_id, team.name,
                                 [item["dest"] for item in published])

    audit(client.config.audit_log, {"action": "distill_publish", "user": user,
                                    "team_id": team_id, "team": team.name,
                                    "published": len(published), "skipped": len(skipped)})
    return {"team_id": team_id, "team_name": team.name, "team_uri": target_dir,
            "published": published, "skipped": skipped}


def _record_publish(client: OVClient, user: str, team_id: str, category: str,
                   src_uri: str, dest: str, content: str) -> None:
    """把「发布到团队」写进共享账本。

    不写账本的话，记忆列表仍然显示「私有」——列表的共享状态完全由账本驱动，
    文件存在与否不参与判断。
    """
    import hashlib
    import uuid

    from src.domain.share import ShareRecord, STATUS_ACTIVE

    store = getattr(client.share_service, "store", None)
    if store is None:
        return
    now = datetime.now(TZ).isoformat(timespec="seconds")
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    record = ShareRecord(
        share_id=uuid.uuid4().hex, owner_user_id=user, category=category,
        src_uri=src_uri, src_hash=digest, src_version=1, share_uri=dest,
        sync_policy="follow", status=STATUS_ACTIVE, shared_at=now, synced_at=now,
        revoked_at=None, last_checked_at=now, team_id=team_id,
    )
    store.upsert(record)


def category_of_uri(uri: str) -> str:
    """从记忆 URI 取分类：.../memories/<category>/<file>。"""
    parts = [p for p in str(uri).split("/") if p]
    if "memories" in parts:
        index = parts.index("memories")
        if index + 1 < len(parts):
            return parts[index + 1]
    return "cases"


def _unique_name(name: str, existing: set[str]) -> str:
    """同名文件加序号，避免覆盖团队里已有的产出。

    注意：OpenViking 写入时会把文件名里的空白规范成下划线
    （实测 "a b.md" 落盘为 "a_b.md"），所以比对必须用规范化后的名字，
    否则会误判为不冲突而覆盖已有文件。
    """
    name = re.sub(r"\s+", "_", name)
    if name not in existing:
        return name
    stem, dot, suffix = name.rpartition(".")
    base, ext = (stem, f".{suffix}") if dot else (name, "")
    index = 2
    while f"{base}-{index}{ext}" in existing:
        index += 1
    return f"{base}-{index}{ext}"
