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
