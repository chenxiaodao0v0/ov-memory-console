"""项目页服务端接口（v2 模型）。

项目是主角，客户/产品只是标签。数据来源是 `viking://resources/projects/`
下的实际目录与 `_project.md`，**不另存一份状态** —— 目录即事实。

与规则页的区别：规则页的配置在 config.json（管理员声明），
项目页的项目本身就是一个目录，所以读写都以 OV 为准。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from src.core.cache import TTLCache
from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.project_service import judge_project, jev_settings, provider_or_error
from src.domain.tenantmem.projects import (
    MEMORY_PAGE_SIZE, MEMORY_PAGE_SIZE_MAX, MEMORY_READ_WORKERS,
    PROJECT_FILE, compile_project, delete_project, inbox_summary, list_projects,
    load_project, project_uri, save_project, validate_project,
)
from src.domain.tenantmem.semantic import JevError

HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404


def _param(query: dict[str, list[str]], name: str, default: str = "") -> str:
    values = query.get(name) or []
    return str(values[0]).strip() if values else default


def _require_admin(client: OVClient) -> tuple[str, str]:
    """项目配置是管理动作：用管理员身份读写，成员只看自己 MCP 里的副本。"""
    return client.admin_key()


def _project_view(client: OVClient, key: str, project_id: str) -> dict[str, Any]:
    project = load_project(client, key, project_id)
    if project is None:
        raise OVError(HTTP_NOT_FOUND, f"项目不存在：{project_id}")
    item = project.to_dict()
    item["uri"] = project_uri(project_id)
    item["errors"] = validate_project(item)
    # 里程碑段单独取出来给前端渲染（卡片正文不整体下发，避免重复）
    from src.domain.tenantmem.milestones import parse_section
    from src.domain.tenantmem.projects import PROJECT_FILE, extract_section

    try:
        card = client.read_uri(key, f"{project_uri(project_id)}/{PROJECT_FILE}")
    except OVError:
        card = ""
    section = extract_section(card)
    item["milestones_section"] = section
    # 界面按「最近的在前」展示：文件里按时间正序存（便于人读），下发时倒序。
    # 同一日期保持原顺序（sort 稳定）。
    item["milestones"] = sorted(parse_section(section),
                                key=lambda item: str(item.get("date") or ""),
                                reverse=True)
    return item


def route_projects(client: OVClient, query: dict[str, list[str]],
                   body: dict[str, Any] | None) -> dict[str, Any]:
    """GET 列出项目；POST 新建或更新一个项目。

    为什么是单个项目提交而不是整批：项目就是目录，一次改一个，
    整批提交在这里没有意义（不像规则配置那样是一份整体文件）。
    """
    key, _ = _require_admin(client)

    if body is None:
        return {"projects": list_projects(client, key),
                "inbox": inbox_summary(client, key)}

    record = body.get("project") if isinstance(body.get("project"), dict) else body
    errors = validate_project(record)
    if errors:
        raise OVError(HTTP_BAD_REQUEST, "项目校验未通过 —— " + "；".join(errors))

    project = compile_project(record)
    existed = load_project(client, key, project.project_id) is not None
    outcomes: list[Any] = []
    outcome = save_project(client, key, project, outcomes)
    if outcome is not None and outcome.error:
        raise OVError(409, f"目录 ACL 设置失败，已中止写入：{outcome.error}")

    return {"project": _project_view(client, key, project.project_id),
            "created": not existed,
            "acl_changed": bool(outcome and outcome.changed)}


def route_project_stakeholders(client: OVClient, query: dict[str, list[str]],
                               body: dict[str, Any] | None = None) -> dict[str, Any]:
    """项目记忆按干系人（客户标签）的分布：筛选胶囊用它显示个数。"""
    project_id = _param(query, "id")
    if not project_id:
        raise OVError(HTTP_BAD_REQUEST, "缺少项目 id")
    key, _ = _require_admin(client)
    files = _memory_files(client, key, project_id)
    tenants = _tenant_index(client, key, project_id, files)
    counts: dict[str, int] = {}
    generic = 0
    for uri, _stamp in files:
        names = [piece for piece in tenants.get(uri, "").split("、") if piece]
        if not names:
            generic += 1
        for name in names:
            counts[name] = counts.get(name, 0) + 1
    return {
        "total": len(files),
        "generic": generic,
        "stakeholders": [{"name": name, "count": count}
                         for name, count in sorted(counts.items(),
                                                   key=lambda kv: (-kv[1], kv[0]))],
    }


def route_project_detail(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """单个项目详情：元数据 + 记忆列表 + 真实 ACL 快照。

    ACL 现场读，不从配置推 —— 配置说给谁开，和目录实际给谁开，是两件事。
    """
    project_id = _param(query, "id")
    if not project_id:
        raise OVError(HTTP_BAD_REQUEST, "缺少项目 id")
    key, _ = _require_admin(client)
    # 记忆列表分页：默认每页 20 条，上限 100（一次读太多文件会明显变慢）
    try:
        offset = max(0, int(_param(query, "offset") or 0))
    except ValueError:
        offset = 0
    try:
        limit = int(_param(query, "limit") or MEMORY_PAGE_SIZE)
    except ValueError:
        limit = MEMORY_PAGE_SIZE
    limit = max(1, min(MEMORY_PAGE_SIZE_MAX, limit))

    stakeholder = _param(query, "stakeholder")
    card = _project_view(client, key, project_id)
    # ACL 快照与记忆列表互不依赖，并行取，节省一次串行等待
    with ThreadPoolExecutor(max_workers=2) as pool:
        acl_future = pool.submit(_acl_snapshot, client, key, project_uri(project_id))
        memories, total, all_total = _memories(
            client, key, project_id, offset=offset, limit=limit,
            stakeholder=stakeholder)
        card["acl"] = acl_future.result()
    card["memories"] = memories
    card["memory_total"] = total
    card["memory_all"] = all_total
    card["memory_stakeholder"] = stakeholder
    card["memory_offset"] = offset
    card["memory_limit"] = limit
    return card


def route_project_delete(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """删项目。**破坏性操作**：目录连同里面的记忆副本一起删。

    只接受显式 confirm，避免界面上误点一下就清掉一个项目的全部归集结果。
    """
    payload = body or {}
    project_id = str(payload.get("id") or _param(query, "id") or "").strip()
    if not project_id:
        raise OVError(HTTP_BAD_REQUEST, "缺少项目 id")
    if str(payload.get("confirm") or "").strip() != project_id:
        raise OVError(HTTP_BAD_REQUEST,
                      f"删除是破坏性操作，需要 confirm 字段等于项目 ID（{project_id}）")
    key, _ = _require_admin(client)
    if load_project(client, key, project_id) is None:
        raise OVError(HTTP_NOT_FOUND, f"项目不存在：{project_id}")
    delete_project(client, key, project_id)
    return {"deleted": project_id}


def route_project_inbox(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """收件箱：客户明确但项目未定的记忆。

    不带 `customer` 参数 → 按客户分组的计数（侧栏用）；
    带 `customer` → 该客户收件箱里的记忆列表（点开查看用）。
    """
    from src.domain.tenantmem.projects import inbox_memories

    key, _ = _require_admin(client)
    customer = str(_param(query, "customer") or "").strip()
    if customer:
        return {"customer": customer,
                "memories": inbox_memories(client, key, customer)}
    return inbox_summary(client, key)


def route_inbox_move(client: OVClient, query: dict[str, list[str]],
                     body: dict[str, Any] | None) -> dict[str, Any]:
    """把收件箱里选中的记忆归入某个项目。

    body {customer, uris: [...], project_id}。先写后删，单条失败不影响其它条。
    """
    from src.domain.tenantmem.inbox_ops import move_to_project

    payload = body or {}
    customer = str(payload.get("customer") or "").strip()
    project_id = str(payload.get("project_id") or "").strip()
    uris = payload.get("uris")
    if not customer or not project_id:
        raise OVError(HTTP_BAD_REQUEST, "缺少 customer 或 project_id")
    if not isinstance(uris, list) or not uris:
        raise OVError(HTTP_BAD_REQUEST, "没有选中任何记忆")
    key, _ = _require_admin(client)
    return move_to_project(client, key, customer, [str(uri) for uri in uris], project_id)


def route_inbox_discard(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """丢弃收件箱里选中的记忆副本。body {customer, uris: [...]}。"""
    from src.domain.tenantmem.inbox_ops import discard

    payload = body or {}
    customer = str(payload.get("customer") or "").strip()
    uris = payload.get("uris")
    if not customer:
        raise OVError(HTTP_BAD_REQUEST, "缺少 customer")
    if not isinstance(uris, list) or not uris:
        raise OVError(HTTP_BAD_REQUEST, "没有选中任何记忆")
    key, _ = _require_admin(client)
    return discard(client, key, customer, [str(uri) for uri in uris])


def route_project_judge(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """判定「哪些记忆属于这个项目」，可选直接归入。

    body {id, limit, apply}。limit 缺省时取配置 jev.judge_limit（0 = 不限）；
    apply 默认 false —— 判定会写文件，先让人看到结论再决定。
    单轮有时间预算，没判完会返回 pending，前端自动续判。
    """
    payload = body or {}
    project_id = str(payload.get("id") or _param(query, "id") or "").strip()
    if not project_id:
        raise OVError(HTTP_BAD_REQUEST, "缺少项目 id")
    raw_limit = payload.get("limit")
    limit = int(raw_limit) if raw_limit is not None else None
    offset = int(payload.get("offset") or 0)
    raw_skip = payload.get("skip")
    skip = {str(uri) for uri in raw_skip} if isinstance(raw_skip, list) else None
    apply = bool(payload.get("apply", False))
    key, _ = _require_admin(client)
    try:
        report = judge_project(client, key, project_id, limit=limit,
                              apply=apply, offset=offset, skip=skip)
    except JevError as exc:
        # 判定服务不可用不是「判定失败」，要让人看出来是服务问题
        raise OVError(503, str(exc)) from exc
    return report.to_dict()


def route_jev_health(client: OVClient, query: dict[str, list[str]],
                     body: dict[str, Any] | None) -> dict[str, Any]:
    """判定服务状态，页面顶部据此提示「判定可用/不可用」。

    路径沿用 `/api/jev/health`（前端已在用），但返回的是**当前判定后端**：
    默认 `genllm`（生成式大模型），也可切回 `jev`。
    """
    settings = jev_settings()
    backend = settings.get("judge_provider") or "genllm"
    info: dict[str, Any] = {"enabled": settings["enabled"], "backend": backend,
                            "base_url": settings["base_url"],
                            "force_review": bool(settings.get("force_review", True)),
                            "auto_threshold": settings["auto_threshold"],
                            "review_threshold": settings["review_threshold"],
                            # 候选闸门：候选太少时先看这几个值
                            "judge_limit": settings.get("judge_limit"),
                            "search_min_score": settings.get("search_min_score"),
                            "search_with_customers": bool(settings.get("search_with_customers")),
                            "exclude_categories": list(settings.get("exclude_categories") or [])}
    if not settings["enabled"]:
        info.update({"ok": False, "message": "判定已关闭"})
        return info
    if backend == "genllm":
        from src.domain.tenantmem.semantic import genllm

        ok, detail = genllm.available()
        info.update({"ok": ok, "model": detail if ok else "",
                     "device": "", "message": "" if ok else f"判定模型不可用：{detail}"})
        return info
    try:
        health = provider_or_error().health()
        info.update({"ok": bool(health.get("ok")), "model": health.get("model", ""),
                     "device": health.get("device", "")})
    except JevError as exc:
        info.update({"ok": False, "message": str(exc)})
    return info


# ---------- 内部 ----------

# 干系人索引缓存：project_id -> (指纹, {uri: tenant})
# 指纹用「文件数 + 最新 modTime」，有新副本进来就自然失效；
# TTL 只作兜底（回填改的是内容、指纹可能不变，靠 pop 主动作废）。
_TENANT_CACHE = TTLCache(3600, maxsize=32, name="project.tenants")


def _memory_files(client: OVClient, key: str, project_id: str) -> list[tuple[str, str]]:
    """项目记忆目录下的 .md：[(uri, modTime)]，按 modTime 倒序。"""
    from src.domain.tenantmem.collector import MEMORY_SUBDIR

    folder = project_uri(project_id, MEMORY_SUBDIR)
    try:
        nodes = client.list_tree(key, folder)
    except OVError:
        return []
    files: list[tuple[str, str]] = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("isDir"):
            continue
        name = str(node.get("rel_path") or node.get("name") or "").strip("/")
        if not name.endswith(".md") or "/" in name:
            continue
        files.append((f"{folder}/{name}", str(node.get("modTime") or "")))
    files.sort(key=lambda item: (item[1], item[0]), reverse=True)
    return files


def _tenant_index(client: OVClient, key: str, project_id: str,
                  files: list[tuple[str, str]]) -> dict[str, str]:
    """uri -> 文件头里的 tenant（干系人）。只给「按干系人筛选」用，进程内缓存。"""
    from src.domain.tenantmem.collector import parse_header

    fingerprint = f"{len(files)}:{files[0][1] if files else ''}"
    cached = _TENANT_CACHE.get(project_id)
    if cached is not None and cached[0] == fingerprint:
        return cached[1]

    def read(uri: str) -> tuple[str, str]:
        try:
            return uri, str(parse_header(client.read_uri(key, uri)).get("tenant") or "")
        except OVError:
            return uri, ""

    with ThreadPoolExecutor(max_workers=MEMORY_READ_WORKERS) as pool:
        mapping = dict(pool.map(read, [uri for uri, _ in files]))
    # 淘汰交给 TTLCache（LRU）：不再「满 32 就全清」——
    # 并发下清空的瞬间会让别的请求读到空表，干系人筛选短暂全丢。
    _TENANT_CACHE.set(project_id, (fingerprint, mapping))
    return mapping


def _tenant_match(tenant: str, stakeholder: str) -> bool:
    """tenant 可能是「星巴克、瑞幸」这种多值；__generic__ 表示没有干系人。"""
    names = [piece for piece in (tenant or "").split("、") if piece]
    if stakeholder == "__generic__":
        return not names
    return stakeholder in names


def _memories(client: OVClient, key: str, project_id: str, *,
              offset: int = 0, limit: int = 20, stakeholder: str = ""
              ) -> tuple[list[dict[str, Any]], int, int]:
    """项目记忆列表，分页返回：不筛选时只读当前页；按干系人筛选时先建索引再分页。

    返回 (当前页行, 筛选后总数, 全部总数)。
    """
    from src.domain.tenantmem.collector import parse_header, sanitize_title
    from src.domain.tenantmem.features import build_feature

    files = _memory_files(client, key, project_id)
    all_total = len(files)
    if stakeholder:
        tenants = _tenant_index(client, key, project_id, files)
        files = [item for item in files
                 if _tenant_match(tenants.get(item[0], ""), stakeholder)]
    total = len(files)
    offset = max(0, offset)
    window = files[offset:offset + limit] if limit else files[offset:]

    def read_one(uri: str) -> tuple[str, str]:
        try:
            return uri, client.read_uri(key, uri)
        except OVError:
            return uri, ""

    uris = [uri for uri, _stamp in window]
    with ThreadPoolExecutor(max_workers=min(MEMORY_READ_WORKERS, max(1, len(uris)))) as pool:
        texts = list(pool.map(read_one, uris))

    out: list[dict[str, Any]] = []
    for uri, text in texts:
        if not text:
            continue
        meta = parse_header(text)
        feature = build_feature({"uri": uri, "user_id": meta.get("owner", "")}, text)
        # 英文原文的记忆会带 zh_title/zh_summary（见 tenantmem.localize），优先显示中文。
        # 英文原标题从中文导读块之后的第一个 H1 取——不改文件也能拿到原文标题。
        zh_title = str(meta.get("zh_title") or "").strip()
        title = zh_title or sanitize_title(feature.title)
        title_en = ""
        marker = "（以下为原文，未改动）"
        if zh_title and marker in text:
            tail = text[text.find(marker) + len(marker):]
            for line in tail.splitlines():
                if line.startswith("# "):
                    title_en = sanitize_title(line[2:].strip())
                    break
        out.append({"uri": uri, "title": title, "title_en": title_en,
                    "summary": str(meta.get("zh_summary") or "").strip(),
                    "owner": meta.get("owner", ""), "source": meta.get("source", ""),
                    "collected_at": meta.get("collected_at", ""),
                    # 项目内干系人（客户），多值用「、」连接；空 = 产品级/通用
                    "stakeholder": meta.get("tenant", "")})
    return out, total, all_total


def _acl_snapshot(client: OVClient, key: str, uri: str) -> dict[str, Any]:
    try:
        data = client.get_acl(key, uri)
    except OVError as exc:
        return {"uri": uri, "error": f"{exc.status} {exc.message}"}
    return {
        "uri": uri,
        "acl_mode": data.get("acl_mode") or "",
        "direct": data.get("direct_entries") or [],
        "effective": data.get("effective_entries") or data.get("direct_entries") or [],
        "tight": (data.get("acl_mode") == "restricted"),
    }

def route_projects_judge_all(client: OVClient, query: dict[str, list[str]],
                             body: dict[str, Any] | None) -> dict[str, Any]:
    """批量判定：一次检索预筛 → 每条记忆对全部项目卡片判一次。

    body {limit, apply, skip, min_score}。
    这是定时调度该用的入口：一次执行就是一个完整收敛过程，
    单轮有时间预算，把返回的 judged_uris 作为下一轮的 skip 续跑，直到 pending=0。
    """
    from src.domain.tenantmem.batch_judge import judge_all_projects

    payload = body or {}
    raw_limit = payload.get("limit")
    limit = int(raw_limit) if raw_limit is not None else None
    raw_skip = payload.get("skip")
    skip = {str(uri) for uri in raw_skip} if isinstance(raw_skip, list) else None
    raw_min = payload.get("min_score")
    min_score = float(raw_min) if raw_min is not None else None
    apply = bool(payload.get("apply", False))
    # incremental：按记忆目录树的时间水位只判「上次之后新增/变更」的候选，
    # 定时任务与前端默认都走这个；显式传 false 才是全量重判。
    incremental = bool(payload.get("incremental", False))
    since = str(payload.get("since") or "").strip() or None
    key, _ = _require_admin(client)
    report = judge_all_projects(client, key, limit=limit, apply=apply,
                                skip=skip, min_score=min_score,
                                incremental=incremental, since=since)
    return report.to_dict()

def route_projects_pending(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None = None) -> dict[str, Any]:
    """待归入清单：判定结论存在服务端，刷新/换端都能看到。"""
    from src.domain.tenantmem import decisions
    from src.domain.tenantmem.projects import list_projects

    key, _ = _require_admin(client)
    data = decisions.summary()
    names = {str(p.get("project_id")): str(p.get("name") or "")
             for p in list_projects(client, key)}
    for group in data["groups"]:
        group["project_name"] = names.get(group["project_id"], "") or group["project_id"]
    return data


def route_projects_apply_pending(client: OVClient, query: dict[str, list[str]],
                                 body: dict[str, Any] | None = None) -> dict[str, Any]:
    """按台账归入：重读正文 → 校验摘要 → 写盘。全程不调模型。"""
    from src.domain.tenantmem import decisions

    payload = body or {}
    raw = payload.get("uris")
    uris = [str(uri) for uri in raw] if isinstance(raw, list) and raw else None
    _require_admin(client)
    return decisions.apply_pending(client, uris)


def route_projects_discard_pending(client: OVClient, query: dict[str, list[str]],
                                   body: dict[str, Any] | None = None) -> dict[str, Any]:
    """丢弃待归入（判定结论作废，不写盘）。"""
    from src.domain.tenantmem import decisions

    payload = body or {}
    raw = payload.get("uris")
    uris = [str(uri) for uri in raw] if isinstance(raw, list) and raw else None
    _require_admin(client)
    return {"discarded": decisions.discard(uris),
            "remaining": len(decisions.list_pending())}


def route_project_stakeholder_backfill(client: OVClient, query: dict[str, list[str]],
                                       body: dict[str, Any] | None) -> dict[str, Any]:
    """按客户名回填一个项目里所有记忆的干系人（纯字面匹配，不调模型）。

    body {id, dry_run}。存量记忆是旧逻辑写的、tenant 字段为空，
    这个接口按「正文是否出现客户名/别名」把它们补上。
    """
    from src.domain.tenantmem.stakeholder import backfill_project

    payload = body or {}
    project_id = str(payload.get("id") or _param(query, "id") or "").strip()
    if not project_id:
        raise OVError(HTTP_BAD_REQUEST, "缺少项目 id")
    key, _ = _require_admin(client)
    dry_run = bool(payload.get("dry_run", False))
    report = backfill_project(client, key, project_id, dry_run=dry_run)
    # 文件头被改写：干系人索引缓存必须作废，否则下一次统计还是旧结果
    if not dry_run and not report.get("error"):
        _TENANT_CACHE.discard(project_id)
    return report

def route_project_memory(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """读一条**项目记忆副本**的正文（含结构化元信息）。

    副本在 `viking://resources/projects/<id>/memory/` 下，要走 `read_uri`
    （`read_content` 只允许读用户自己的记忆空间）。只允许读项目记忆目录，
    防止拿这个接口当任意文件读取用。
    """
    from src.domain.tenantmem.collector import parse_header, sanitize_title, strip_header
    from src.domain.tenantmem.projects import (
        INBOX_NAME, MEMORY_SUBDIR, PROJECTS_ROOT,
    )

    uri = str(_param(query, "uri") or "").strip()
    if not uri:
        raise OVError(HTTP_BAD_REQUEST, "缺少 uri")
    prefix = f"{PROJECTS_ROOT}/"
    in_project = f"/{MEMORY_SUBDIR}/" in uri or f"/{INBOX_NAME}/" in uri
    if not uri.startswith(prefix) or not in_project:
        raise OVError(HTTP_BAD_REQUEST, "只能读项目记忆或收件箱目录下的副本")
    key, _ = _require_admin(client)
    try:
        raw = client.read_uri(key, uri)
    except OVError as exc:
        raise OVError(exc.status, f"读取失败：{exc.message}") from exc

    meta = parse_header(raw)
    content = strip_header(raw)
    # 收件箱副本没有中文导读块（没有 zh_title），标题要能从正文里兜出来，
    # 否则详情头部是空的
    from src.domain.tenantmem.features import build_feature

    feature = build_feature({"uri": uri, "category": meta.get("category", "")}, content)
    # 中文导读块后面的英文原文标题：`（以下为原文，未改动）` 之后第一个 H1
    title_en = ""
    marker = "（以下为原文，未改动）"
    if marker in content:
        tail = content[content.find(marker) + len(marker):]
        for line in tail.splitlines():
            if line.startswith("# "):
                title_en = sanitize_title(line[2:].strip())
                break
    return {
        "uri": uri,
        "title": sanitize_title(str(meta.get("zh_title") or "") or feature.title),
        "title_en": title_en,
        "summary": str(meta.get("zh_summary") or ""),
        "owner": meta.get("owner", ""),
        "category": meta.get("category", ""),
        "stakeholder": meta.get("tenant", ""),
        "source": meta.get("source", ""),
        "collected_at": meta.get("collected_at", ""),
        "matched_in": meta.get("matched_in", ""),
        "content": content,
    }

def route_project_milestones(client: OVClient, query: dict[str, list[str]],
                             body: dict[str, Any] | None) -> dict[str, Any]:
    """提炼一个项目的关键里程碑，写回 `_project.md` 的「关键里程碑」段。

    body {id, dry_run}。整段覆盖（幂等），不追加。
    """
    from src.domain import jobs
    from src.domain.tenantmem.milestones import refine

    payload = body or {}
    project_id = str(payload.get("id") or _param(query, "id") or "").strip()
    if not project_id:
        raise OVError(HTTP_BAD_REQUEST, "缺少项目 id")
    key, _ = _require_admin(client)
    dry_run = bool(payload.get("dry_run", False))
    # 同一项目并发提炼会互相抢 _project.md 的写锁（OV 返回 409），
    # 白烧一次模型调用，所以这里直接挡掉重复提交。
    for running in jobs.active():
        if running.get("kind") == "milestone" and running.get("label") == project_id:
            raise OVError(409, "该项目已有提炼任务在进行中，等它完成再点")
    # 默认异步：提炼要调一次大模型（约 40 秒），同步请求会让页面干等。
    # 进度由右下角「任务悬浮球」显示；dry_run 保持同步，方便排查。
    if payload.get("async", True) and not dry_run:
        def task(job_id: str) -> None:
            def report(done: int, total: int, current: str) -> None:
                jobs.progress(job_id, done=done, total=total, current=current)

            result = refine(client, key, project_id, progress=report)
            jobs.set_result(job_id, result)
            if result.get("error"):
                raise RuntimeError(result["error"])

        return jobs.start_task("milestone", project_id, task, total=4)
    return refine(client, key, project_id, dry_run=dry_run)
