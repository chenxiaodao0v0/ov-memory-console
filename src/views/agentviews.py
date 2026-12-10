"""记忆代理页的路由：控制台只给"期望态"，不碰成员机器上的文件。

约定与其它 route_* 一致：`(client, query, body) → dict`，服务实例挂在
`client.agent_service` 上，错误统一抛 OVError。
"""

from __future__ import annotations

from typing import Any

from src.core.ovclient import OVClient, OVError
from src.domain.agentcfg import parse_clients


def _param(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name) or []
    return values[0].strip() if values else ""


def _require(value: str, name: str) -> str:
    if not value:
        raise OVError(400, f"缺少参数 {name}")
    return value


def _service(client: OVClient):
    service = getattr(client, "agent_service", None)
    if service is None:
        raise OVError(503, "记忆代理服务未装配（服务端启动时未初始化）")
    return service


def route_agent_profile(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """某人的接入档案：记忆归属、可选归属、客户端状态、配置版本。"""
    user = _require(_param(query, "user"), "user")
    return _service(client).profile(user)


def route_agent_identity(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """切换记忆归属。body: {identity} + {user} 或 {token}。

    App 在成员机器上跑，拿不到控制台 token，所以也接受下发令牌：
    令牌只对应一个人，切不了别人的归属。identity 形如 personal / team:<team_id>。
    """
    payload = body or {}
    identity = _require(str(payload.get("identity") or "").strip(), "identity")
    service = _service(client)
    token = str(payload.get("token") or "").strip()
    if token:
        member = service.store.member_by_token(token)
        if member is None:
            raise OVError(401, "下发令牌无效或已重签，请在 App 里重新绑定")
        user = str(member["user_id"])
    else:
        user = _require(str(payload.get("user") or "").strip(), "user")
    return service.set_identity(user, identity)


def route_agent_token(client: OVClient, query: dict[str, list[str]],
                      body: dict[str, Any] | None) -> dict[str, Any]:
    """签发（或重签）下发令牌，返回给页面用于拼"一键配置"命令。"""
    payload = body or {}
    user = _require(str(payload.get("user") or "").strip(), "user")
    token = _service(client).issue_token(user)
    # 令牌不写审计正文，只记"谁重签过"
    return {"token": token}


def route_agent_bind(client: OVClient, query: dict[str, list[str]],
                     body: dict[str, Any] | None) -> dict[str, Any]:
    """用网关钥匙绑定身份（App 首次启动时调用，不需要控制台登录态）。"""
    service = _service(client)
    key = str((body or {}).get("key") or "").strip()
    return service.bind(_require(key, "key"))


def route_agent_teamkeys(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """把本人所在团队的网关钥匙交给 App 本地管理。body: {token}。

    用下发令牌鉴权（App 拿不到控制台 token），令牌只对应一个人，
    所以只会给出他自己所在团队的钥匙。
    """
    payload = body or {}
    token = _require(str(payload.get("token") or "").strip(), "token")
    service = _service(client)
    member = service.store.member_by_token(token)
    if member is None:
        raise OVError(401, "下发令牌无效或已重签，请在 App 里重新绑定")
    return {"teams": service.team_keys(str(member["user_id"]))}


def route_agent_ovkey(client: OVClient, query: dict[str, list[str]],
                      body: dict[str, Any] | None) -> dict[str, Any]:
    """换 OpenViking 用户钥匙（WorkBuddy 的 MCP 用这把，不是 ovgw_）。

    body: {token}。令牌只对应一个人，所以只会给出他自己的钥匙。
    """
    payload = body or {}
    token = _require(str(payload.get("token") or "").strip(), "token")
    service = _service(client)
    member = service.store.member_by_token(token)
    if member is None:
        raise OVError(401, "下发令牌无效或已重签，请在 App 里重新绑定")
    return service.ov_user_key(str(member["user_id"]))


def route_agent_bundle(client: OVClient, query: dict[str, list[str]],
                       body: dict[str, Any] | None) -> dict[str, Any]:
    """工具拉取期望态。

    两种鉴权方式：
    - `?token=`：工具用下发令牌，只能拿到自己的；
    - `?user=`：控制台页面自己预览用。
    """
    service = _service(client)
    token = _param(query, "token")
    if token:
        member = service.store.member_by_token(token)
        if member is None:
            raise OVError(401, "下发令牌无效或已重签，请在页面上重新生成")
        return service.bundle(str(member["user_id"]))
    user = _require(_param(query, "user"), "user")
    return service.bundle(user)


def route_agent_report(client: OVClient, query: dict[str, list[str]],
                       body: dict[str, Any] | None) -> dict[str, Any]:
    """工具上报各客户端状态。body: {token, clients: [{id, state, version, platform, detail}]}"""
    payload = body or {}
    token = _require(str(payload.get("token") or "").strip(), "token")
    clients = parse_clients(payload.get("clients"))
    return _service(client).report(token, clients)


def route_agent_enabled(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """切换某客户端的接管开关。body: {token, client, enabled}"""
    payload = body or {}
    token = _require(str(payload.get("token") or "").strip(), "token")
    client_id = _require(str(payload.get("client") or "").strip(), "client")
    if "enabled" not in payload:
        raise OVError(400, "缺少 enabled")

    service = _service(client)
    member = service.store.member_by_token(token)
    if member is None:
        raise OVError(401, "下发令牌无效或已重签，请在页面上重新生成")
    return service.set_client_enabled(str(member["user_id"]), client_id, bool(payload.get("enabled")))


def route_agent_models(client: OVClient, query: dict[str, list[str]],
                       body: dict[str, Any] | None) -> dict[str, Any]:
    """保存某人为某个客户端挑的可用模型。

    body: {token, client, models}
    用「下发令牌」鉴权而不是控制台 token：App 在成员机器上跑，拿不到也不该拿控制台 token。
    令牌只对应一个人，所以只能改自己的选择。
    """
    payload = body or {}
    token = _require(str(payload.get("token") or "").strip(), "token")
    client_id = _require(str(payload.get("client") or "").strip(), "client")
    models = payload.get("models")
    if not isinstance(models, dict):
        raise OVError(400, "models 必须是对象")

    service = _service(client)
    member = service.store.member_by_token(token)
    if member is None:
        raise OVError(401, "下发令牌无效或已重签，请在页面上重新生成")
    return service.set_client_models(str(member["user_id"]), client_id, models)


def route_agent_members(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """管理员视角：团队成员接入总览。"""
    return _service(client).overview()


def route_agent_installer(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """桌面端安装包信息（最新产物 + 下载地址）。

    页面上的「下载」按钮走免 token 的 /download/memory-agent.exe，
    这里只提供文件名/版本/大小用于展示。
    """
    from src.domain.agent_installer import installer_info, platform_installers

    info = installer_info()
    info["platforms"] = platform_installers()
    return info


def route_agent_events(client: OVClient, query: dict[str, list[str]],
                       body: dict[str, Any] | None) -> dict[str, Any]:
    try:
        limit = int(_param(query, "limit") or 50)
    except ValueError:
        limit = 50
    return {"events": _service(client).store.events(limit)}


# ---------- 记忆代理 App：案例分享 ----------
# 安全边界：user 一律从下发令牌反查，忽略前端传的 user；
# 所有 URI 必须属于本人个人空间，切团队归属也不影响这里（只看个人记忆）。

def _agent_user(client: OVClient, body: dict[str, Any] | None,
                query: dict[str, list[str]] | None = None) -> str:
    """从 token 反查 user；App 请求都带 token，绝不接受前端指定 user。"""
    token = str((body or {}).get("token") or "").strip()
    if not token and query:
        token = _param(query, "token")
    member = _service(client).store.member_by_token(token) if token else None
    if member is None:
        raise OVError(401, "下发令牌无效或已重签，请在 App 里重新绑定身份")
    return str(member["user_id"])


def _assert_personal_uri(user: str, uri: str) -> str:
    """只接受本人个人空间的记忆 URI，防越权分享别人的记忆。"""
    prefix = f"viking://user/{user}/memories/"
    if not uri.startswith(prefix):
        raise OVError(400, "只能操作自己个人空间的记忆")
    return uri


def route_agent_share_cases(client: OVClient, query: dict[str, list[str]],
                            body: dict[str, Any] | None) -> dict[str, Any]:
    """列出本人个人空间的案例：默认全部，可按团队前缀筛选。

    团队回流案例名带团队前缀（team-xxx），前缀从 URI 直接算、零额外 IO；
    只列本人个人空间，不涉及团队空间或别人的记忆。
    """
    from src.domain.compose import list_cases
    from src.domain import compose_cases

    user = _agent_user(client, body, query)
    try:
        page = int(_param(query, "page") or 1)
    except ValueError:
        page = 1
    try:
        size = int(_param(query, "size") or 10)
    except ValueError:
        size = 10
    data = list_cases(client, user, query=_param(query, "q"), page=page, size=size,
                      refresh=_param(query, "refresh") in ("1", "true", "yes"),
                      prefix=_param(query, "prefix"))
    try:
        shared = compose_cases.shared_case_uris(user)
    except Exception:                          # noqa: BLE001 - 徽章失败不影响列表
        shared = set()
    for row in data.get("cases") or []:
        row["shared"] = row.get("uri") in shared
    return data

def route_agent_share_original(client: OVClient, query: dict[str, list[str]],
                               body: dict[str, Any] | None) -> dict[str, Any]:
    """分享原件：把本人案例/经验的副本写到共享区（不经过大模型提炼）。"""
    payload = body or {}
    user = _agent_user(client, payload)
    uris = [_assert_personal_uri(user, str(u).strip())
            for u in (payload.get("uris") or []) if str(u).strip()]
    if not uris:
        raise OVError(400, "缺少 uris")
    policy = str(payload.get("policy") or "follow")
    return client.share_service.share(user, uris, policy, True)


def route_agent_share_distill(client: OVClient, query: dict[str, list[str]],
                              body: dict[str, Any] | None) -> dict[str, Any]:
    """提炼并分享：一个案例 + 它关联的 experience 交给大模型生成新文档。

    复用 compose 的后台任务机制，返回 job_id 供 App 轮询进度。
    """
    from src.domain import jobs
    from src.domain.compose import compose

    payload = body or {}
    user = _agent_user(client, payload)
    case_uri = _assert_personal_uri(user, str(payload.get("case_uri") or "").strip())
    if not case_uri:
        raise OVError(400, "缺少 case_uri")
    instruction = str(payload.get("instruction") or "")

    def worker(item, report):
        try:
            result = compose(client, user, case_uri=case_uri, instruction=instruction)
            jobs.set_result(item, {"result": result})
            report(item, True, None)
        except Exception as exc:                # noqa: BLE001
            jobs.set_result(item, {"error": str(exc)[:300]})
            report(item, False, str(exc)[:200])

    label = case_uri.rsplit("/", 1)[-1][:-3][:40]
    return jobs.start("compose", label, ["提炼并分享"], worker, actor=user)


def route_agent_share_content(client: OVClient, query: dict[str, list[str]],
                              body: dict[str, Any] | None) -> dict[str, Any]:
    """案例详情：正文 + 关联经验名，供 App 点案例时展开抽屉。"""
    from src.domain.compose import case_detail
    user = _agent_user(client, body, query)
    case_uri = _assert_personal_uri(user, str((body or {}).get("uri") or "").strip())
    if not case_uri:
        raise OVError(400, "缺少 uri")
    return case_detail(client, user, case_uri)
