"""OpenViking 共享记忆控制台 —— 服务端客户端封装。

职责边界（实测结论，勿改）：
- 管理面（列账号/列用户/取 user key）只能用 root key；root key 被服务端硬性禁止访问数据面。
- 数据面（列记忆/读正文）只能用「该用户自己的 key」，admin 也读不到别人的个人记忆。
- 写入共享区与设置 ACL 只能用 admin key：服务端 has_implicit_manage 要求 role == admin。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from src.paths import ROOT as _ROOT
from src.core.aclops import AclOpsMixin
from src.core import aclops as _aclops

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

DEFAULT_CONFIG_PATH = "config.json"
ROOT_KEY_ENV = "OV_ROOT_KEY"
CONFIG_PATH_ENV = "OV_CONSOLE_CONFIG"
# 容器/平台部署时最常覆盖的三项：口令、上游地址、账号。
# 口令尤其不能进仓库，否则镜像一构建就带着明文凭据。
TOKEN_ENV = "OV_CONSOLE_TOKEN"
SERVER_URL_ENV = "OV_SERVER_URL"
ACCOUNT_ENV = "OV_ACCOUNT_ID"
DB_URL_ENV = "OV_DB_URL"
# 内网自签证书的环境：容器里 config.json 不进镜像，需要环境变量关掉校验。
TLS_VERIFY_ENV = "OV_TLS_VERIFY"

def _env_bool(name: str, default: bool) -> bool:
    """把环境变量解析成布尔；bool("false") 是 True，必须显式处理。"""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")

# 服务端 pathlock 超时约 17ms，并发写同一路径会返回 409 ResourceBusyError，需重试。
RETRY_STATUSES = frozenset({409})
# 删除比写入更容易撞锁：写后语义处理会持锁数十秒，故单独给更长的重试预算。
DELETE_ATTEMPTS = 6
DELETE_RETRY_DELAY_SECONDS = 3.0
BUSY_MARKER = "is being processed"
# 新建目录尚无索引记录时 set_acl 会被拒（v0.5.3 行为），需先触发索引再重试。
ACL_TARGET_ATTEMPTS = 5
ACL_TARGET_RETRY_SECONDS = 1.5
ACL_PROBE_FILENAME = ".acl-probe.md"
# set_acl 会撞 pathlock（"lock acquire timed out"），与删除同理需要重试
ACL_SET_ATTEMPTS = 5
NOT_FOUND_STATUS = 404
FORBIDDEN_STATUS = 403
ANONYMOUS_STATUS = 0

MEMORY_URI_TEMPLATE = "viking://user/{user_id}/memories/{category}"
USER_MEMORY_PREFIX = "viking://user/{user_id}/"
SHARE_READ_PRINCIPAL = "user:*"
SHARE_READ_LEVEL = "read"
SHARE_ACL_MODE = "restricted"

# fs/tree 的遍历深度与节点上限：events 按 年/月/日 分层，深度需留足。
TREE_LEVEL_LIMIT = 9
TREE_NODE_LIMIT = 2000

_SSL_CONTEXTS: dict[bool, ssl.SSLContext] = {}


def _ssl_context(verify: bool) -> ssl.SSLContext:
    """按是否需要校验复用同一个 SSLContext（读一次证书链就够）。"""
    ctx = _SSL_CONTEXTS.get(verify)
    if ctx is None:
        ctx = ssl.create_default_context()
        if not verify:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        _SSL_CONTEXTS[verify] = ctx
    return ctx


class OVError(RuntimeError):
    """带 HTTP 状态码的服务端错误。status=0 表示网络层失败。"""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"HTTP {status}: {message}" if status else message)
        self.status = status
        self.message = message

@dataclass(frozen=True)
class Config:
    server_url: str
    root_key: str
    account_id: str
    admin_user: str
    publish_root: str
    share_root: str
    categories: tuple[str, ...]
    http_host: str
    http_port: int
    request_timeout_seconds: float
    retry_attempts: int
    retry_delay_seconds: float
    tls_verify: bool
    share_readonly: bool
    db_url: str
    audit_log: Path
    team_sync_interval_seconds: int = 1800
    team_sync_concurrency: int = 12
    team_sync_member_concurrency: int = 2
    team_sync_min_idle_seconds: int = 1800
    team_sync_max_sessions: int = 30
    team_sync_max_messages: int = 400
    team_sync_lease_seconds: int = 600
    # products = 复制 commit 产物（默认，零 LLM 提炼）；messages = 重放原材料（旧路径）
    team_backflow_mode: str = "products"
    team_memcopy_types: tuple[str, ...] = ("cases", "experiences", "entities")
    team_memcopy_parallel: int = 4
    # 副本生命周期：默认不限（0）；团队记忆按无界设计，仅在需要临时收紧时设上限
    team_memcopy_per_member_limit: int = 0
    team_memcopy_prune_batch: int = 50
    team_memcopy_retention_days: int = 0
    # 租户记忆归集：白名单 {租户中文名: [别名...]}。
    # 放配置里而不是写死代码，换租户/加别名不用改程序。
    tenant_tenants: dict[str, tuple[str, ...]] = field(default_factory=dict)
    tenant_batch_limit: int = 200
    tenant_memory_enabled: bool = False
    tenant_memory_interval_hours: float = 24.0
    team_key_policy: str = "memory-on"
    team_key_upstreams: tuple[str, ...] = ("company-gateway",)
    # 记忆代理：各客户端该用哪些模型（团队策略）。空 = 用 domain/agentcfg 里的默认值。
    # 例：{"claude-code": {"default": "...", "sonnet": "...", "opus": "...", "haiku": "..."}}
    agent_models: dict[str, dict[str, str]] = field(default_factory=dict)
    console_token: str = ""

def load_config(path: Path | str | None = None) -> Config:
    """读取配置。root key 优先取环境变量，避免把密钥落盘。"""
    resolved = Path(path or os.environ.get(CONFIG_PATH_ENV, DEFAULT_CONFIG_PATH))
    if not resolved.is_absolute():
        resolved = _ROOT / resolved
    raw = json.loads(resolved.read_text(encoding="utf-8"))
    audit_log = Path(raw.get("audit_log", "audit.log"))
    if not audit_log.is_absolute():
        # 以 data/ 开头的相对路径跟随数据目录（容器里可用 OV_DATA_DIR 改挂载点），
        # 其余相对路径仍相对项目根，行为与以前一致。
        data_dir = Path(os.environ.get("OV_DATA_DIR") or (_ROOT / "data"))
        if audit_log.parts and audit_log.parts[0] == "data":
            audit_log = data_dir.joinpath(*audit_log.parts[1:])
        else:
            audit_log = _ROOT / audit_log
    root_key = os.environ.get(ROOT_KEY_ENV) or raw.get("root_key") or ""
    if not root_key:
        raise OVError(ANONYMOUS_STATUS, f"缺少 root key：请在 {resolved.name} 填 root_key 或设置环境变量 {ROOT_KEY_ENV}")
    return Config(
        server_url=str(os.environ.get(SERVER_URL_ENV) or raw["server_url"]).rstrip("/"),
        root_key=root_key,
        account_id=str(os.environ.get(ACCOUNT_ENV) or raw.get("account_id") or ""),
        admin_user=str(raw.get("admin_user") or ""),
        publish_root=str(raw.get("publish_root") or "viking://resources/share").rstrip("/"),
        share_root=str(raw.get("share_root") or "viking://resources/share").rstrip("/"),
        categories=tuple(raw.get("categories") or ()),
        http_host=str(raw.get("http_host") or "127.0.0.1"),
        http_port=int(raw.get("http_port") or 8765),
        request_timeout_seconds=float(raw.get("request_timeout_seconds") or 60),
        retry_attempts=max(1, int(raw.get("retry_attempts") or 1)),
        retry_delay_seconds=float(raw.get("retry_delay_seconds") or 0),
        tls_verify=_env_bool(TLS_VERIFY_ENV, bool(raw.get("tls_verify", True))),
        share_readonly=bool(raw.get("share_readonly", False)),
        db_url=str(os.environ.get(DB_URL_ENV) or raw.get("db_url") or ""),
        team_sync_interval_seconds=int(raw.get("team_sync_interval_seconds") or 1800),
        team_sync_concurrency=int(raw.get("team_sync_concurrency") or 12),
        team_sync_member_concurrency=int(raw.get("team_sync_member_concurrency") or 2),
        team_sync_min_idle_seconds=int(raw.get("team_sync_min_idle_seconds") if raw.get("team_sync_min_idle_seconds") is not None else 1800),
        team_sync_max_sessions=int(raw.get("team_sync_max_sessions") or 30),
        team_sync_max_messages=int(raw.get("team_sync_max_messages") or 400),
        team_sync_lease_seconds=int(raw.get("team_sync_lease_seconds") or 600),
        team_backflow_mode=str(raw.get("team_backflow_mode") or "products").strip(),
        team_memcopy_types=tuple(raw.get("team_memcopy_types") or ("cases", "experiences", "entities")),
        team_memcopy_parallel=max(1, int(raw.get("team_memcopy_parallel") or 4)),
        team_memcopy_per_member_limit=int(raw.get("team_memcopy_per_member_limit") or 0),
        team_memcopy_prune_batch=max(1, int(raw.get("team_memcopy_prune_batch") or 50)),
        team_memcopy_retention_days=int(raw.get("team_memcopy_retention_days") or 0),
        tenant_tenants={
            str(name).strip(): tuple(str(a).strip() for a in (aliases or ()) if str(a).strip())
            for name, aliases in (raw.get("tenant_tenants") or {}).items()
            if str(name).strip()
        },
        tenant_batch_limit=int(raw.get("tenant_batch_limit") or 200),
        tenant_memory_enabled=bool(raw.get("tenant_memory_enabled")),
        tenant_memory_interval_hours=float(raw.get("tenant_memory_interval_hours") or 24),
        team_key_policy=str(raw.get("team_key_policy") or "memory-on"),
        team_key_upstreams=tuple(raw.get("team_key_upstreams") or ("company-gateway",)),
        agent_models={
            str(client_id): {str(slot): str(model) for slot, model in (mapping or {}).items()
                             if str(model).strip()}
            for client_id, mapping in (raw.get("agent_models") or {}).items()
            if isinstance(mapping, dict)
        },
        console_token=str(os.environ.get(TOKEN_ENV) or raw.get("console_token")
                          or os.environ.get("CONSOLE_TOKEN") or ""),
        audit_log=audit_log,
    )

class OVClient(AclOpsMixin):
    """OpenViking 服务端访问封装。root key 与各用户 key 均不出本进程。"""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._account_id: str | None = None
        self._admin_key: str | None = None
        self._admin_user: str | None = None
        self._shared_roots: dict[str, str | None] = {}

    # ---- HTTP 基础设施 ----

    def _request(
        self,
        method: str,
        path: str,
        key: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        url = self.config.server_url + path
        if params:
            url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
        headers = {"X-API-Key": key, "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        last: OVError | None = None
        total = max(self.config.retry_attempts, 1)
        for attempt in range(total):
            try:
                payload = self._send(method, url, headers, data)
            except OVError as exc:
                # 409 等临时状态可重试；超时/连接类错误在跨网络环境同样值得重试
                retryable = exc.status in RETRY_STATUSES or _is_network_error(exc)
                if retryable and attempt + 1 < total:
                    last = exc
                    # 409 是 pathlock（通常几百毫秒释放），用短固定间隔；
                    # 网络类错误才用递增退避，避免一次卡顿就等很久
                    delay = (0.4 if exc.status in RETRY_STATUSES
                             else self.config.retry_delay_seconds * (attempt + 1))
                    time.sleep(delay)
                    continue
                raise
            # 有的接口（如网关 /admin/keys）直接回平铺对象/数组，没有 {status,result} 外壳
            if isinstance(payload, dict) and "result" in payload:
                return payload["result"]
            return payload
        raise last or OVError(ANONYMOUS_STATUS, "请求未执行")

    def _send(self, method: str, url: str, headers: dict[str, str], data: bytes | None) -> dict[str, Any]:
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        # SSL context 复用：每次新建要重读系统证书链，实测是单请求的主要额外开销
        context = _ssl_context(bool(self.config.tls_verify))
        try:
            with urllib.request.urlopen(request, timeout=self.config.request_timeout_seconds, context=context) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise OVError(exc.code, _error_detail(exc.read().decode("utf-8", "replace"))) from exc
        except urllib.error.URLError as exc:
            raise OVError(ANONYMOUS_STATUS, f"连接失败: {exc.reason}") from exc
        except TimeoutError as exc:
            raise OVError(ANONYMOUS_STATUS, f"请求超时: {url}") from exc
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise OVError(ANONYMOUS_STATUS, f"响应不是 JSON: {raw[:200]}") from exc

    # ---- 管理面（root key）----

    def resolve_account(self) -> str:
        if self._account_id:
            return self._account_id
        if self.config.account_id:
            self._account_id = self.config.account_id
            return self._account_id
        accounts = self._request("GET", "/api/v1/admin/accounts", self.config.root_key) or []
        if not accounts:
            raise OVError(ANONYMOUS_STATUS, "服务端没有可用账号")
        self._account_id = accounts[0]["account_id"]
        return self._account_id

    def list_users_raw(self) -> list[dict[str, Any]]:
        account_id = self.resolve_account()
        return self._request("GET", f"/api/v1/admin/accounts/{account_id}/users", self.config.root_key) or []

    def users(self) -> list[dict[str, Any]]:
        """对外暴露的用户清单，绝不包含 api_key。"""
        return [
            {
                "user_id": user.get("user_id"),
                "role": user.get("role"),
                "has_key": bool(user.get("api_key")),
            }
            for user in self.list_users_raw()
        ]

    def user_key(self, user_id: str) -> str:
        for user in self.list_users_raw():
            if user.get("user_id") == user_id:
                key = user.get("api_key") or ""
                if not key:
                    raise OVError(ANONYMOUS_STATUS, f"{user_id} 没有明文 api_key（服务端可能启用了 key 哈希）")
                return key
        raise OVError(NOT_FOUND_STATUS, f"用户不存在: {user_id}")

    def admin_key(self) -> tuple[str, str]:
        if self._admin_key and self._admin_user:
            return self._admin_key, self._admin_user
        users = self.list_users_raw()
        admins = [user for user in users if str(user.get("role", "")).lower() == "admin"]
        if self.config.admin_user:
            admins = [user for user in admins if user.get("user_id") == self.config.admin_user] or [
                user for user in users if user.get("user_id") == self.config.admin_user
            ]
        for user in admins:
            key = user.get("api_key") or ""
            if key:
                self._admin_key, self._admin_user = key, str(user.get("user_id"))
                return self._admin_key, self._admin_user
        raise OVError(ANONYMOUS_STATUS, "找不到带明文 key 的 admin 账号，无法写入共享区")

    @staticmethod
    def key_fingerprint(key: str) -> str:
        """key 的短指纹：只用于台账与展示，不可逆。"""
        import hashlib
        return hashlib.sha256(str(key or "").strip().encode("utf-8")).hexdigest()[:16]

    def create_user(self, user_id: str) -> str:
        """建 OpenViking 用户，返回一次性下发的 user_key。

        实测 user_id 只接受 ASCII（中文返回 400），调用方需先校验。
        """
        account_id = self.resolve_account()
        payload = self._request("POST", f"/api/v1/admin/accounts/{account_id}/users",
                                self.config.root_key, body={"user_id": user_id, "role": "user"})
        return str((payload or {}).get("user_key") or "")

    def delete_user(self, user_id: str) -> None:
        account_id = self.resolve_account()
        self._request("DELETE", f"/api/v1/admin/accounts/{account_id}/users/{user_id}",
                      self.config.root_key)

    def gateway_create_key(self, user_id: str, name: str) -> dict[str, str]:
        """给某个用户签一把网关 key。明文只返回一次，落库由调用方负责。"""
        account_id = self.resolve_account()
        payload = self._request(
            "POST", f"/gateway/admin/keys?account_id={account_id}", self.config.root_key,
            body={
                "name": name,
                "user_id": user_id,
                "policy_id": self.config.team_key_policy,
                "upstream_ids": list(self.config.team_key_upstreams),
            },
        )
        entry = payload if isinstance(payload, dict) else {}
        return {"key": str(entry.get("key") or ""), "key_id": str(entry.get("id") or "")}

    def gateway_delete_key(self, key_id: str) -> None:
        if not key_id:
            return
        account_id = self.resolve_account()
        self._request("DELETE", f"/gateway/admin/keys/{key_id}?account_id={account_id}",
                      self.config.root_key)

    def gateway_key_id_of(self, key: str) -> str:
        """按明文 key 的前缀反查 key_id（吊销时要用）。"""
        prefix = str(key or "")[:9]
        if not prefix:
            return ""
        admin_key, _ = self.admin_key()
        for entry in self.gateway_keys(admin_key):
            if str(entry.get("prefix") or "") == prefix:
                return str(entry.get("id") or "")
        return ""

    def gateway_keys(self, key: str) -> list[dict[str, Any]]:
        """读网关侧的 key 目录（只读）：id 是 key 的 sha256，另有 name / user_id / prefix。"""
        result = self._request(
            "GET", "/gateway/admin/keys", key, params={"account_id": self.resolve_account()}
        )
        return result if isinstance(result, list) else []

    def gateway_models(self, key: str) -> list[str]:
        """列网关对外提供的模型名。

        与 `_request` 不同，这条路由只认网关钥匙（`ovgw_`），头是
        `Authorization: Bearer`；拿 OV 的 root key 或用户 key 都会 401（实测）。
        因此单独发一次请求，不套 `_request`。
        """
        url = self.config.server_url.rstrip("/") + "/gateway/v1/models"
        request = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        # 与 _request 一致地应用 tls_verify：内网自签证书环境下若不传 context，
        # 这里会 CERTIFICATE_VERIFY_FAILED，bind 把它误报成"钥匙失效"。
        context = _ssl_context(bool(self.config.tls_verify))
        with urllib.request.urlopen(request, timeout=self.config.request_timeout_seconds,
                                    context=context) as response:
            payload = json.loads(response.read().decode("utf-8"))
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            return []
        names = {str(item.get("id")) for item in data
                 if isinstance(item, dict) and item.get("id")}
        return sorted(names)

    # ---- 数据面（按用户身份）----

    def list_memories(self, user_id: str, category: str | None = None) -> list[dict[str, Any]]:
        """列出某用户的记忆文件。

        events 等分类按 events/YYYY/MM/DD 分层，fs/ls 的 recursive 只返回目录，
        因此必须用 fs/tree（同时返回目录与文件，并带 size / modTime / L0 摘要）。
        """
        key = self.user_key(user_id)
        categories = [category] if category else list(self.config.categories)
        entries: list[dict[str, Any]] = []
        for name in categories:
            uri = MEMORY_URI_TEMPLATE.format(user_id=user_id, category=name)
            try:
                nodes = self._request(
                    "GET",
                    "/api/v1/fs/tree",
                    key,
                    params={"uri": uri, "level_limit": TREE_LEVEL_LIMIT, "node_limit": TREE_NODE_LIMIT},
                ) or []
            except OVError as exc:
                if exc.status == NOT_FOUND_STATUS:
                    continue
                raise
            for node in nodes:
                if isinstance(node, dict) and node.get("isDir"):
                    continue
                entries.append(
                    {
                        "user_id": user_id,
                        "category": name,
                        "uri": raw_uri(node),
                        "size": int(node.get("size") or 0) if isinstance(node, dict) else 0,
                        "mod_time": str(node.get("modTime") or "") if isinstance(node, dict) else "",
                    }
                )
        entries.sort(key=lambda item: item["mod_time"], reverse=True)
        return entries

    def read_content(self, user_id: str, uri: str) -> str:
        prefix = USER_MEMORY_PREFIX.format(user_id=user_id)
        if not raw_uri(uri).startswith(prefix):
            raise OVError(400, f"只允许读取 {prefix} 下的内容")
        key = self.user_key(user_id)
        result = self._request("GET", "/api/v1/content/read", key, params={"uri": raw_uri(uri)})
        return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)

    def read_uri(self, key: str, uri: str, raw: bool = False) -> str:
        """按指定身份读任意 URI（共享区副本用）。

        raw=False 时服务端会剥掉 MEMORY_FIELDS 元数据块；
        需要解析 links/version 时必须用 raw=True。
        """
        params = {"uri": raw_uri(uri)}
        if raw:
            params["raw"] = "true"
        result = self._request("GET", "/api/v1/content/read", key, params=params)
        return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)

    def write_text(self, key: str, uri: str, content: str) -> None:
        """写文本（wait=false，避免等语义处理超时）。"""
        self._request(
            "POST",
            "/api/v1/content/write",
            key,
            body={"uri": raw_uri(uri), "content": content, "mode": "replace", "wait": False},
        )

    def list_tree(self, key: str, uri: str) -> list[dict[str, Any]]:
        """递归列出目录树（含文件）。供共享区孤儿文件扫描使用。"""
        payload = self._request(
            "GET", "/api/v1/fs/tree", key,
            params={"uri": raw_uri(uri), "level_limit": str(TREE_LEVEL_LIMIT),
                    "node_limit": str(TREE_NODE_LIMIT)},
        )
        if isinstance(payload, list):
            return payload
        nodes = (payload or {}).get("result")
        return nodes if isinstance(nodes, list) else []

    # ---- 记忆提炼（OpenViking 原生 memory 模式编译）----

    def search(self, key: str, query: str, target_uri: str | None = None,
               limit: int = 10, score_threshold: float = 0.0) -> dict[str, Any]:
        """语义检索。返回 memories / resources / skills 三类的扁平列表。

        实测要点：
        - 只对「已建索引」的内容有效；历史存量需先 reindex
        - 团队目录同样可检索（resources 类），用于分享前查重
        - 结果按 score 降序，thinking 时不要依赖 entries 字段（实际是 memories/resources/skills）
        """
        body: dict[str, Any] = {"query": query, "limit": limit}
        if target_uri:
            body["target_uri"] = raw_uri(target_uri)
        if score_threshold > 0:
            body["score_threshold"] = score_threshold
        result = self._request("POST", "/api/v1/search/search", key, body=body) or {}
        hits: list[dict[str, Any]] = []
        for kind in ("memories", "resources", "skills"):
            for item in result.get(kind) or []:
                hits.append({**item, "kind": kind})
        hits.sort(key=lambda x: float(x.get("score") or 0), reverse=True)
        return {"query": query, "target_uri": target_uri, "hits": hits,
                "total": result.get("total") or len(hits)}

    def reindex(self, key: str, uri: str, mode: str = "semantic_and_vectors",
                wait: bool = True) -> dict[str, Any]:
        """重建某个 URI 的语义/向量索引。单文件约 2.4 秒，整目录约 95 秒。"""
        return self._request("POST", "/api/v1/content/reindex", key,
                             body={"uri": raw_uri(uri), "mode": mode, "wait": wait}) or {}

    def compile_memory(self, key: str, to: str, instruction: str | None = None) -> dict[str, Any]:
        """对记忆目录做原地提炼（`compile --skill memory`）。

        实测：OpenViking 用自身的 ExtractLoop + MemoryUpdater 整合目录内经验，
        模型会自行 ls/search/read 后产出 add/update/delete。
        限制：`to` 必须落在 `viking://user/<id>/memories/**`，resources 会被拒绝。
        会修改用户私有记忆，调用方必须先确认。
        """
        body: dict[str, Any] = {"to": raw_uri(to), "skill": "memory"}
        if instruction:
            body["instruction"] = instruction
        return self._request("POST", "/api/v1/compile", key, body=body) or {}

    def get_task(self, key: str, task_id: str) -> dict[str, Any]:
        """查异步任务（compile/reindex 等）状态与结果。"""
        return self._request("GET", f"/api/v1/tasks/{task_id}", key) or {}

    def reindex(self, key: str, uri: str, mode: str = "semantic_and_vectors", wait: bool = False) -> dict[str, Any]:
        """重建索引，让 ACL 变更同步到检索层。

        实测：ACL 改动后直读立即生效，但检索索引里存的是旧的权限副本，
        必须 reindex 才能让「搜不到」与「读不到」一致。
        - vectors_only：约 3 秒，但 rebuilt_records=0，权限副本不会刷新
        - semantic_and_vectors：约 80 秒/目录，会真正重建记录并写入新权限
        故默认用 semantic_and_vectors + wait=False，异步入队不阻塞界面。
        """
        return self._request(
            "POST", "/api/v1/content/reindex", key,
            body={"uri": raw_uri(uri), "mode": mode, "wait": wait, "recursive": True},
        ) or {}

    def delete_path(self, key: str, uri: str, recursive: bool = True) -> None:
        """删除文件/目录（服务端自带向量清理）。

        写后短时间内语义处理仍持 pathlock，会返回 ResourceBusy；这里单独加重试，
        比 _request 的默认退避更耐心（实测可持锁数十秒）。
        """
        last: OVError | None = None
        for attempt in range(DELETE_ATTEMPTS):
            try:
                self._request(
                    "DELETE",
                    "/api/v1/fs",
                    key,
                    params={"uri": raw_uri(uri), "recursive": "true" if recursive else "false"},
                )
                return
            except OVError as exc:
                if not _is_busy(exc):
                    raise
                last = exc
                time.sleep(DELETE_RETRY_DELAY_SECONDS * (attempt + 1))
        raise last or OVError(ANONYMOUS_STATUS, "删除失败")

    # ---- 写共享区（admin key）----

    def tighten_share_acl(self, target_root: str | None = None) -> dict[str, Any]:
        """手动收紧共享区权限（语义处理结束后重试用）。"""
        admin_key, admin_user = self.admin_key()
        root = (target_root or self.config.publish_root).rstrip("/")
        warning = self._ensure_shared_root(admin_key, root)
        return {"target_root": root, "admin_user": admin_user, "acl_warning": warning}

    def publish(self, user_id: str, uris: Sequence[str], target_root: str | None = None) -> dict[str, Any]:
        admin_key, admin_user = self.admin_key()
        root = (target_root or self.config.publish_root).rstrip("/")
        # 测试环境通常不需要只读约束，默认不碰 ACL，避免误改账号级权限。
        acl_warning = self._ensure_shared_root(admin_key, root) if self.config.share_readonly else None
        results = []
        for uri in uris:
            try:
                results.append(self._publish_one(admin_key, admin_user, user_id, uri, root))
            except OVError as exc:
                results.append({"src_uri": raw_uri(uri), "ok": False, "status": exc.status, "error": exc.message})
        # v0.5.3 起，目录在建立索引前无法设置 ACL；写入完成后补设一次。
        if self.config.share_readonly and acl_warning and any(item.get("ok") for item in results):
            acl_warning = self._apply_share_acl(admin_key, root)
        return {"target_root": root, "admin_user": admin_user, "acl_warning": acl_warning, "results": results}

    def _publish_one(self, admin_key: str, admin_user: str, user_id: str, uri: str, root: str) -> dict[str, Any]:
        src_uri = raw_uri(uri)
        content = self.read_content(user_id, src_uri)
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        # 统一落到 share/<user>/<category>/：与分享、案例分享的目录约定保持一致
        target = f"{root}/{user_id}/{category_of(src_uri)}/{slug_of(src_uri)}.md"
        self.write_text(admin_key, target, with_provenance(content, user_id, src_uri, digest))
        return {
            "src_uri": src_uri,
            "target_uri": target,
            "ok": True,
            "src_hash": digest,
            "src_user": user_id,
            "synced_by": admin_user,
        }

    def _ensure_shared_root(self, admin_key: str, root: str) -> str | None:
        """建共享根目录并尝试设只读 ACL。返回告警文本（None 表示已收紧）。"""
        cached = self._shared_roots.get(root)
        if cached is None and root in self._shared_roots:
            return None
        self.mkdir(admin_key, root)
        # 上次没收紧成功则本次再试：语义处理持锁会持续数分钟，靠多次发布自愈。
        return self._apply_share_acl(admin_key, root)

    def _apply_share_acl(self, admin_key: str, root: str) -> str | None:
        """把共享根设为 restricted + 全员只读。失败只告警，不吞掉已发布的内容。"""
        if not self.acl_enabled():
            account_id = self.resolve_account()
            warning = (
                f"账号 {account_id} 未启用 ACL，共享区只能全员可写。请用 root key 开启："
                f'PATCH /api/v1/admin/accounts/{account_id}/settings  body {{"acl":{{"enabled":true}}}}'
            )
            self._shared_roots[root] = warning
            return warning
        try:
            self.set_acl(admin_key, root, [{"principal": SHARE_READ_PRINCIPAL, "level": SHARE_READ_LEVEL}],
                         SHARE_ACL_MODE)
        except OVError as exc:
            warning = f"未能收紧共享区权限（{exc.message}）：请确认账号已开启 ACL，否则全员可改写共享记忆"
            self._shared_roots[root] = warning
            return warning
        self._shared_roots[root] = None
        return None

def raw_uri(value: Any) -> str:
    """fs/ls 在 simple 模式下返回字符串；非 simple 模式返回对象。统一取出 URI。"""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for field in ("uri", "path", "name"):
            if isinstance(value.get(field), str):
                return value[field]
    return str(value)

def category_of(uri: str) -> str:
    parts = [part for part in uri.split("/") if part]
    if "memories" in parts:
        index = parts.index("memories")
        if index + 1 < len(parts) - 1:
            return parts[index + 1]
    return "misc"

def slug_of(uri: str) -> str:
    name = uri.rstrip("/").rsplit("/", 1)[-1]
    if name.endswith(".md"):
        name = name[: -len(".md")]
    safe = "".join(char if char.isalnum() or char in "-_." else "-" for char in name)
    safe = safe.strip("-._") or "memory"
    return safe[:120]

def with_provenance(content: str, user_id: str, src_uri: str, digest: str) -> str:
    header = (
        "---\n"
        f"title: {slug_of(src_uri)}\n"
        f"src_user: {user_id}\n"
        f"src_uri: {src_uri}\n"
        f"src_hash: {digest}\n"
        f"synced_at: {utc_now()}\n"
        "synced_by: ov-memory-console\n"
        "---\n\n"
    )
    return header + content.lstrip()

def utc_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# 写进文件正文的时间戳统一用北京时间。
# 容器多半跑在 UTC，上面 `astimezone()` 会给出 +00:00，落到成员记忆文件里
# 就变成「由控制台复制于 2026-11-25T03:12:08+00:00」——人一看就是错的（差 8 小时）。
DISPLAY_TZ = timezone(timedelta(hours=8))


def display_now() -> str:
    """给人看的时间：北京时间，带 +08:00 偏移。"""
    return datetime.now(DISPLAY_TZ).isoformat(timespec="seconds")

PROVENANCE_END = "<!-- MEMORY_FIELDS"

def split_memory_body(raw: str) -> str:
    """只取正文：截掉 MEMORY_FIELDS 元数据块（实测元数据占文件体积中位数约 49%）。

    backlink 累积会导致整文件反复重写但正文不变，用整文件 hash 会误判漂移。
    """
    index = raw.find(PROVENANCE_END)
    return raw if index < 0 else raw[:index]

def memory_version(raw: str) -> int:
    """从 MEMORY_FIELDS 解析 version，仅用于展示与「该重提炼了」提示。"""
    match = re.search(r'"version"\s*:\s*(\d+)', raw)
    return int(match.group(1)) if match else 1

LINK_TO_URI = re.compile(r'"to_uri"\s*:\s*"([^"]+)"')

def linked_targets(raw: str, category: str) -> list[str]:
    """解析 case/experience 的 links，返回指定分类下的关联 uri。

    实测：case 的 MEMORY_FIELDS.links[] 用 to_uri 指向它关联的 experiences
    与 trajectories（link_type 一律 related_to）。共享 case 时默认连带这些经验。
    """
    marker = f"/memories/{category}/"
    seen: list[str] = []
    for match in LINK_TO_URI.finditer(raw):
        uri = match.group(1)
        if marker in uri and uri not in seen:
            seen.append(uri)
    return seen

def audit(log_path: Path, record: dict[str, Any]) -> None:
    line = json.dumps({"ts": utc_now(), **record}, ensure_ascii=False)
    try:
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        return

def tail_audit(log_path: Path, limit: int) -> list[dict[str, Any]]:
    if limit <= 0 or not log_path.exists():
        return []
    with log_path.open("r", encoding="utf-8") as handle:
        lines = handle.readlines()[-limit:]
    entries = []
    for line in lines:
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(entries))

NETWORK_ERROR_MARKERS = (
    "handshake", "timed out", "timeout", "connection", "temporary failure",
    "name or service not known", "reset by peer", "unreachable",
)


def _is_network_error(exc: OVError) -> bool:
    """判断是否为网络层临时故障（跨网络环境常见，值得重试）。"""
    message = (exc.message or "").lower()
    return any(marker in message for marker in NETWORK_ERROR_MARKERS)


def _is_busy(exc: OVError) -> bool:
    """判断是否为"资源处理中"导致的临时失败。"""
    return exc.status in RETRY_STATUSES or BUSY_MARKER in (exc.message or "")

def _error_detail(raw: str) -> str:
    if not raw:
        return "服务端返回空响应体"
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return raw.strip()[:300]
    error = payload.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error)[:300]
    if isinstance(error, str):
        return error[:300]
    return str(payload.get("detail") or payload)[:300]

# ---- 把 aclops 需要的符号注入其命名空间（模块加载尾部执行一次）----
_aclops.bind(
    OVError=OVError,
    raw_uri=raw_uri,
    _is_busy=_is_busy,
    ANONYMOUS_STATUS=ANONYMOUS_STATUS,
    NOT_FOUND_STATUS=NOT_FOUND_STATUS,
    DELETE_RETRY_DELAY_SECONDS=DELETE_RETRY_DELAY_SECONDS,
    ACL_TARGET_ATTEMPTS=ACL_TARGET_ATTEMPTS,
    ACL_TARGET_RETRY_SECONDS=ACL_TARGET_RETRY_SECONDS,
    ACL_PROBE_FILENAME=ACL_PROBE_FILENAME,
    ACL_SET_ATTEMPTS=ACL_SET_ATTEMPTS,
)
