"""案例分享的 HTTP 路由。

账号隔离原则：**所有操作只针对当前登录身份自己的数据**。
- 列表只读 `user` 自己的 cases
- 生成只用 `user` 自己的记忆
- 分享与撤回只允许 `user` 本人发起，且撤回时校验 owner
前端不提供「切换账号发别人的案例」这类入口，后端也不接受 `actor != user`。
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from src.domain.compose import case_detail, compose, list_cases
from src.core.ovclient import OVClient, OVError, audit
from src.domain.share import STATUS_ACTIVE, STATUS_REVOKED, utc_now

HTTP_BAD_REQUEST = 400
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
# 案例文档的落点：团队/全员区都放在 _distilled 下，和提炼产物同一个位置
DISTILLED_DIR = "_distilled"
# 账本里用这个前缀标记「来自案例分享」，便于与提炼产出区分
BUNDLE_PREFIX = "compose:"


def _need(value: str, name: str) -> str:
    if not value:
        raise OVError(HTTP_BAD_REQUEST, f"缺少 {name}")
    return value


def _safe_name(title: str, fallback: str) -> str:
    """标题转文件名：去掉路径与非法字符，空白归一。"""
    import re
    name = re.sub(r"[\\/:*?\"<>|\n\r\t]", "_", title).strip(" ._")
    name = re.sub(r"\s+", " ", name)
    return name[:80] or fallback


def route_compose_cases(client: OVClient, query: dict[str, list[str]]) -> dict[str, Any]:
    """列出当前账号自己的案例。"""
    user = _need((query.get("user") or [""])[0], "user")
    q = (query.get("q") or [""])[0]
    page = int((query.get("page") or ["1"])[0] or 1)
    # 一页 10 条：只读这一页的正文，避免全量扫描拖慢首屏
    size = min(100, max(5, int((query.get("size") or ["10"])[0] or 10)))
    # 页面「刷新」按钮传 refresh=1：绕过清单/元信息缓存
    refresh = (query.get("refresh") or [""])[0] in ("1", "true", "yes")
    data = list_cases(client, user, query=q, page=page, size=size, refresh=refresh)
    # 已分享的案例打徽章：拿一次映射，避免逐条查库
    try:
        from src.domain import compose_cases
        shared = compose_cases.shared_case_uris(user)
    except Exception:                           # noqa: BLE001 - 徽章失败不影响列表
        shared = set()
    for row in data.get("cases") or []:
        row["shared"] = row.get("uri") in shared
    return data


def route_compose_start(client: OVClient,
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """把生成包装成后台任务，立即返回 job_id。

    生成要 30-60 秒，同步接口会让页面一直转圈、失败也看不出原因。
    改为后台跑、前端轮询进度，关掉或刷新页面都能恢复。
    """
    from src.domain import jobs

    payload = body or {}
    user = _need(str(payload.get("user") or ""), "user")
    case_uri = _picked_case(payload, user)
    instruction = str(payload.get("instruction") or "")
    label = case_uri.rsplit("/", 1)[-1][:-3][:40]

    # 预分配 job_id：worker 一启动就需要知道往哪个任务回写结果，
    # 否则要等 jobs.start 返回，存在竞态
    import uuid as _uuid
    job_id = _uuid.uuid4().hex

    def worker(item: str, report) -> None:
        try:
            result = compose(client, user, case_uri=case_uri,
                             instruction=instruction)
            jobs.set_result(job_id, {"result": result})
            report(item, True, None)
        except Exception as exc:                  # noqa: BLE001
            jobs.set_result(job_id, {"error": str(exc)[:300]})
            report(item, False, str(exc)[:200])

    job = jobs.start("compose", label, ["提炼并分享"], worker,
                     actor=user, job_id=job_id)
    audit(client.config.audit_log, {"action": "compose_start", "user": user,
                                    "cases": 1, "case": label, "job_id": job["id"]})
    return job


def _picked_case(payload: dict[str, Any], user: str) -> str:
    """取出并校验「当前这一个案例」。只允许自己目录下的案例，防止构造别人的 URI。"""
    case_uri = str(payload.get("case_uri") or "").strip()
    legacy = [str(u) for u in (payload.get("case_uris") or []) if u]
    if not case_uri and legacy:
        if len(legacy) > 1:
            raise OVError(HTTP_BAD_REQUEST, "一次只能分享一个案例")
        case_uri = legacy[0]
    if not case_uri:
        raise OVError(HTTP_BAD_REQUEST, "请选择一个案例")
    own_prefix = f"viking://user/{user}/memories/cases/"
    if not case_uri.startswith(own_prefix):
        raise OVError(HTTP_FORBIDDEN, f"只能使用自己目录下的案例: {case_uri}")
    return case_uri


def route_compose_case(client: OVClient,
                       query: dict[str, list[str]]) -> dict[str, Any]:
    """单个案例的详情（前端点案例展开抽屉）。"""
    user = _need((query.get("user") or [""])[0], "user")
    case_uri = _picked_case({"case_uri": (query.get("uri") or [""])[0]}, user)
    return case_detail(client, user, case_uri)


def route_compose_preview(client: OVClient,
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """提炼案例文档内容，只返回不落盘。"""
    payload = body or {}
    user = _need(str(payload.get("user") or ""), "user")
    case_uri = _picked_case(payload, user)
    return compose(client, user, case_uri=case_uri,
                   instruction=str(payload.get("instruction") or ""))


def _share_targets(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """分享目标：**目前只支持全员共享区**。

    团队空间牵扯成员可见性和离职回收，暂时不开放；带 team 的请求直接拒绝，
    而不是静默降级（避免用户以为发到团队了）。
    """
    targets = payload.get("targets") or []
    if not targets:
        return [{"scope": "global"}]
    for target in targets:
        if str(target.get("scope") or "") != "global":
            raise OVError(HTTP_BAD_REQUEST, "目前只支持分享到全员共享区")
    return [{"scope": "global"}]


def route_compose_publish(client: OVClient,
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """分享到全员共享区（团队空间暂未开放）。"""
    payload = body or {}
    user = _need(str(payload.get("user") or ""), "user")
    title = _need(str(payload.get("title") or "").strip(), "title")
    content = str(payload.get("content") or "")
    if not content.strip():
        raise OVError(HTTP_BAD_REQUEST, "没有可分享的内容")
    targets = _share_targets(payload)
    case_uri = str(payload.get("case_uri") or "").strip()

    key = client.user_key(user)
    bundle_id = BUNDLE_PREFIX + uuid.uuid4().hex[:12]
    filename = _safe_name(title, "案例分享") + ".md"
    published: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for target in targets:
        scope = str(target.get("scope") or "")
        try:
            directory = f"{client.config.share_root.rstrip('/')}/{user}/{DISTILLED_DIR}"
            uri = f"{directory}/{filename}"
            # content/write 对已存在文件是「合并」语义，重复分享会让正文翻倍，
            # 所以同名时先删再写（这是我们在记忆写入上踩过的坑）
            try:
                client.delete_path(key, uri)
            except OVError:
                pass
            client.write_text(key, uri, content)
            share_id = _record(client, user, uri, target.get("team_id"),
                               bundle_id, content)
            published.append({"scope": scope, "team_id": target.get("team_id"),
                              "uri": uri, "share_id": share_id})
        except OVError as exc:
            failed.append({"scope": scope, "team_id": target.get("team_id"),
                           "error": str(exc)})
        except Exception as exc:                        # noqa: BLE001
            failed.append({"scope": scope, "team_id": target.get("team_id"),
                           "error": f"{type(exc).__name__}: {exc}"})

    # 记「案例 → 已分享文档」的对应关系，案例列表据此显示「已分享」徽章
    if published:
        from src.domain import compose_cases
        try:
            compose_cases.remember(user, bundle_id, case_uri)
        except Exception:                       # noqa: BLE001 - 徽章失败不影响分享
            pass

    client.config.audit_log and _audit(client, {
        "action": "compose_publish", "user": user, "title": title,
        "bundle_id": bundle_id, "ok": len(published), "failed": len(failed)})
    return {"bundle_id": bundle_id, "published": published, "failed": failed}


def _bundle_groups(records: list[Any]) -> list[dict[str, Any]]:
    """把共享记录按 bundle 聚合成「已分享」列表。

    **只保留还有生效目标的 bundle**：全部撤回（失效）的不再显示——
    列表里一堆已撤销的条目没有操作价值，只会让人以为还分享着。
    """
    groups: dict[str, dict[str, Any]] = {}
    for rec in records:
        note = getattr(rec, "sync_policy", "") or ""
        if not note.startswith(BUNDLE_PREFIX):
            continue
        group = groups.setdefault(note, {"bundle_id": note, "title": "",
                                         "created_at": rec.shared_at, "targets": []})
        # 从落点路径反推标题
        name = rec.share_uri.split("/")[-1]
        if name.endswith(".md"):
            group["title"] = name[:-3]
        group["targets"].append({
            "share_id": rec.share_id, "scope": "team" if rec.team_id else "global",
            "team_id": rec.team_id, "uri": rec.share_uri, "status": rec.status})
    visible: list[dict[str, Any]] = []
    for group in groups.values():
        if not any(item["status"] == STATUS_ACTIVE for item in group["targets"]):
            continue                      # 全部失效：不展示
        group["targets"].sort(key=lambda t: (t["scope"], t["team_id"] or ""))
        group["active_count"] = sum(1 for t in group["targets"] if t["status"] == STATUS_ACTIVE)
        visible.append(group)
    return sorted(visible, key=lambda g: g["created_at"], reverse=True)


def route_compose_published(client: OVClient,
                            query: dict[str, list[str]]) -> dict[str, Any]:
    """列出自己分享过的文档（按 bundle 聚合，便于整份撤回）。

    只返回**仍然生效**的：全部撤回的整包不出现（见 `_bundle_groups`）。
    """
    user = _need((query.get("user") or [""])[0], "user")
    records = client.share_service.store.list([STATUS_ACTIVE, STATUS_REVOKED],
                                              owner=user)
    bundles = _bundle_groups(records)
    return {"total": len(bundles), "bundles": bundles}


def route_compose_bundle(client: OVClient,
                         query: dict[str, list[str]]) -> dict[str, Any]:
    """单个案例文档的详情：标题、分享时间、分享目标、**正文**（抽屉里展示）。

    正文从分享落点读：落点在共享区，管理员 key 才读得到（用户 key 只能读自己空间）。
    """
    user = _need((query.get("user") or [""])[0], "user")
    bundle_id = _need((query.get("bundle_id") or [""])[0], "bundle_id")
    records = [rec for rec in client.share_service.store.list(
                   [STATUS_ACTIVE, STATUS_REVOKED], owner=user)
               if (getattr(rec, "sync_policy", "") or "") == bundle_id]
    if not records:
        raise OVError(HTTP_NOT_FOUND, f"案例文档不存在：{bundle_id}")

    records.sort(key=lambda rec: rec.shared_at, reverse=True)
    head = records[0]
    name = head.share_uri.split("/")[-1]
    title = name[:-3] if name.endswith(".md") else name
    admin_key, _ = client.admin_key()
    try:
        content = client.read_uri(admin_key, head.share_uri)
    except OVError as exc:
        content = ""
        read_error = str(exc)[:200]
    else:
        read_error = ""
    targets = sorted(
        ({"share_id": rec.share_id,
          "scope": "team" if rec.team_id else "global",
          "team_id": rec.team_id, "uri": rec.share_uri, "status": rec.status}
         for rec in records),
        key=lambda item: (item["scope"], item["team_id"] or ""))
    return {
        "bundle_id": bundle_id,
        "title": title,
        "created_at": head.shared_at,
        "targets": targets,
        "content": content,
        "chars": len(content),
        "read_error": read_error,
    }


def route_compose_revoke(client: OVClient,
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """撤回。支持按 share_id 单条，或按 bundle_id 整包全收。"""
    payload = body or {}
    user = _need(str(payload.get("user") or ""), "user")
    share_id = str(payload.get("share_id") or "")
    bundle_id = str(payload.get("bundle_id") or "")
    if not share_id and not bundle_id:
        raise OVError(HTTP_BAD_REQUEST, "需要 share_id 或 bundle_id")

    ids: list[str] = []
    if share_id:
        # 先校验归属：越权必须整体失败，不能混在 failed 里返回 200
        record = client.share_service.store.get(share_id)
        if record is None:
            raise OVError(HTTP_NOT_FOUND, f"共享不存在: {share_id}")
        if record.owner_user_id != user:
            raise OVError(HTTP_FORBIDDEN, "只能撤回自己分享的案例文档")
        ids = [share_id]
    else:
        for rec in client.share_service.store.list([STATUS_ACTIVE], owner=user):
            if (getattr(rec, "sync_policy", "") or "") == bundle_id:
                ids.append(rec.share_id)
    if not ids:
        raise OVError(HTTP_NOT_FOUND,
                      "没有找到可撤回的记录（可能已全部撤回，或不属于当前账号）")

    revoked: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for rid in ids:
        try:
            # revoke 内部会校验 owner，非本人直接 403
            result = client.share_service.revoke(rid, actor=user)
            revoked.append({"share_id": rid, "uri": result.get("share_uri"),
                            "team_id": result.get("team_id")})
        except OVError as exc:
            failed.append({"share_id": rid, "error": str(exc)})
    # 整包撤完后，案例列表的「已分享」徽章也要消失
    if bundle_id and revoked and not failed:
        from src.domain import compose_cases
        try:
            compose_cases.forget(bundle_id)
        except Exception:                       # noqa: BLE001
            pass

    return {"revoked": revoked, "failed": failed,
            "note": f"已收回 {len(revoked)} 处共享，检索索引约 1 分钟后清理完毕"
                    if revoked else "没有收回任何内容"}


def _record(client: OVClient, user: str, uri: str, team_id: str | None,
            bundle_id: str, content: str) -> str:
    """写共享账本。不写的话列表仍显示私有——共享状态完全由账本驱动。"""
    import hashlib

    from src.domain.share import ShareRecord

    store = getattr(client.share_service, "store", None)
    if store is None:
        return ""
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    # 同一份文档重复分享：唯一索引 ux_share_active 建在 (owner, src_uri, team) 上，
    # 再插一条会撞键。内容没变就当幂等直接返回；内容变了就复用原 share_id 覆盖。
    existing = next(
        (rec for rec in store.list([STATUS_ACTIVE], owner=user)
         if rec.src_uri == uri and (rec.team_id or None) == (team_id or None)), None)
    if existing is not None and existing.src_hash == digest:
        return existing.share_id
    share_id = existing.share_id if existing is not None else uuid.uuid4().hex
    now = utc_now()
    store.upsert(ShareRecord(
        share_id=share_id, owner_user_id=user, category="cases",
        src_uri=uri, src_hash=digest, src_version=1, share_uri=uri,
        # sync_policy 复用为文档标识：撤回时按它整份定位
        sync_policy=bundle_id, status=STATUS_ACTIVE,
        shared_at=now, synced_at=now, revoked_at=None,
        last_checked_at=now, team_id=team_id,
    ))
    return share_id


def _audit(client: OVClient, record: dict[str, Any]) -> None:
    path = getattr(client.config, "audit_log", None)
    if not path:
        return
    record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **record}
    try:
        from pathlib import Path
        with Path(path).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass
