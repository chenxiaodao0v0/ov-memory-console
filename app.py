"""OpenViking 共享记忆控制台 —— 本地 HTTP 服务与进程装配。

只监听本机（或指定网卡），root key 与各用户 key 始终留在服务端进程内，浏览器拿不到任何密钥。
路由函数在 `api_routes.py`。
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import socket
import signal
import threading
import time
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from src.core import db
from src.core.ovclient import OVClient, OVError, load_config
from src.domain.agent_installer import DOWNLOAD_PATH, latest_installer
from src.paths import DATA
from src.views.tenantviews import init_tenant_scheduler
from src.views.api_routes import (BASE_DIR, HTTP_BAD_GATEWAY, HTTP_BAD_REQUEST, HTTP_NOT_FOUND,
                        HTTP_OK, HTTP_SERVER_ERROR, HTTP_UNAUTHORIZED, ROUTES,
                        STATIC_TYPES, WEB_DIR, read_version)
from src.domain.distill import reconcile_pending
from src.domain.distill_store import DistillStore
from src.domain.agentcfg import AgentService, AgentStore
from src.domain.share import ShareService, ShareStore
from src.domain.teams import TeamService, TeamStore
from src.domain.teamsync import TeamSyncService, TeamSyncStore, start_scheduler

# 安装包下载：Range 头（断点续传）+ HTTP 状态码
_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)$")
HTTP_PARTIAL_CONTENT = 206
HTTP_RANGE_NOT_SATISFIABLE = 416

# 免 token 的 API：健康检查；以及 /api/team/join —— 插件在同事机器上用这把接口
# 自助登记回流关系，身份由「贴进来的 gateway key 能反查到本账号用户」保证，
# 不再另发控制台 token（控制台界面同事本来也用不到）。/api/identity/resolve 同理：
# 只回 key 的名字与 user_id、不回 key 本身，用来给同事机器上的掩码标签补名字。其余 /api/* 仍要 token。
# 真正公开的接口：健康检查、以及「贴 gateway key 自助登记」类
# （身份由 key 反查保证，不另发控制台 token）。
TOKEN_FREE_PATHS = frozenset({
    "/api/health",
    "/api/team/join", "/api/team/leave", "/api/identity/resolve",
    # App 首次启动的绑定：凭「网关钥匙」自鉴权（service.bind 拿 key 反查用户），
    # 没有 apply token 可用。只回这把钥匙对应那一个人的档案。
    "/api/agent/bind",
})

# 记忆代理接口：成员机器上的小工具只有「下发令牌」（apply_token），
# 拿不到也不该拿到控制台 token。
#
# **不能放进 TOKEN_FREE_PATHS**：这些路由同时支持「控制台页面用 user 预览/改归属」，
# 免 token 就等于谁都能按 user 读别人的档案、甚至改别人的记忆归属
# （实测曾可匿名 POST 改 identity）。通行条件是二选一：
#   - 控制台 token 有效（页面/管理员）
#   - 请求里带了 apply token（真伪由路由查库校验）
APPLY_TOKEN_PATHS = frozenset({"/api/agent/bundle", "/api/agent/report",
                               "/api/agent/identity", "/api/agent/teamkeys",
                               "/api/agent/ovkey", "/api/agent/models",
                               "/api/agent/enabled", "/api/agent/share/cases",
                               "/api/agent/share/content", "/api/agent/share/original",
                                "/api/agent/share/distill"})

# POST 的 apply token 在请求体里，因此鉴权前要先读 body；设上限防超大请求
MAX_BODY_BYTES = 2 * 1024 * 1024

class ConsoleServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], client: OVClient) -> None:
        super().__init__(address, ConsoleHandler)
        self.client = client


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "OVMemoryConsole/1.0"
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlparse(self.path)
        # 平台部署时控制台挂在 OV 域名的 /admin 子路径下，网关做路径透传
        # （不剥前缀），请求到这儿仍是 /admin/api/...。统一剥掉前缀，
        # 让下面的静态文件、路由、token 校验都按根路径工作——控制台自身
        # 无需认识 /admin，本地 8765 直连也照常工作。
        path = parsed.path
        if path == "/admin":
            # HTML 里的 CSS/JS 是相对路径（app.css 等）。访问 /admin（无尾斜杠）
            # 时浏览器会把它们解析成 /app.css，打到域名根路径（OV Studio）而 404。
            # 重定向到 /admin/ 后，相对路径才正确落在 /admin/app.css。
            self.send_response(302)
            self.send_header("Location", "/admin/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path.startswith("/admin/"):
            path = path[len("/admin"):] or "/"
        query = urllib.parse.parse_qs(parsed.query)
        if method == "GET" and path in ("/", "/index.html"):
            self._send_index()
            return
        if method == "GET" and path == DOWNLOAD_PATH:
            self._send_installer()
            return
        # 按文件名下载（多平台安装包）：/download/ov-memory-agent-0.2.8-arm64.dmg
        if method == "GET" and path.startswith("/download/"):
            self._send_installer(os.path.basename(path[len("/download/"):]))
            return
        if method == "GET" and self._send_static(path):
            return
        route = ROUTES.get((method, path))
        if route is None:
            self._send_json(HTTP_NOT_FOUND, {"error": f"未知路由 {method} {path}"})
            return
        try:
            # 先读 body：POST 的 apply token 在请求体里，鉴权需要它。
            # 读失败（非法 JSON）在鉴权前就返回 400 是可以接受的——
            # 它不泄露任何资源，也不会执行任何写操作。
            body = self._read_json() if method == "POST" else None
        except OVError as exc:
            self._send_json(exc.status or HTTP_BAD_REQUEST, {"error": exc.message})
            return
        if not self._token_ok(path, query, body):
            self._send_json(HTTP_UNAUTHORIZED, {"error": "控制台 token 缺失或不匹配"})
            return
        try:
            self._send_json(HTTP_OK, route(self.server.client, query, body))
        except OVError as exc:
            self._send_json(exc.status or HTTP_BAD_GATEWAY, {"error": exc.message})
        except Exception as exc:  # 兜底：任何异常都要回到浏览器，而不是静默断开
            self._send_json(HTTP_SERVER_ERROR, {"error": f"{type(exc).__name__}: {exc}"})

    def _token_ok(self, path: str, query: dict[str, list[str]],
                  body: dict[str, Any] | None = None) -> bool:
        """配置了 console_token 时的通行判定。

        三类路径：
        1. 非 API / 公开接口 → 放行；
        2. 记忆代理接口 → 控制台 token **或** apply token（二选一）；
        3. 其余 API → 必须带控制台 token。

        **不再接受 `?token=` 冒充控制台 token**：URL 会进访问日志与 Referer。
        """
        expected = str(getattr(self.server.client.config, "console_token", "") or "")
        if not expected:
            return True
        if not path.startswith("/api/"):
            return True
        supplied = self.headers.get("X-Console-Token") or ""
        if hmac.compare_digest(str(supplied), expected):
            return True
        if path in APPLY_TOKEN_PATHS:
            # apply token 只证明「是某个成员的小工具」，具体是谁由路由查库决定；
            # 路由拿不到有效令牌时会 401，所以这里只看「有没有」。
            apply_token = (query.get("token") or [""])[0] or str((body or {}).get("token") or "")
            return bool(str(apply_token).strip())
        return path in TOKEN_FREE_PATHS

    def _send_installer(self, name: str = "") -> None:
        """下载记忆代理安装包。

        125MB 不能一次读进内存，按块流式发送；支持 Range 以支持浏览器断点续传。
        免 token：浏览器直接点链接下载时带不了自定义头，且安装包本身不是机密。
        name 非空时按文件名取（多平台：exe / dmg / zip），只在安装包目录内找，防目录穿越。
        """
        target = None
        if name:
            # 只接受简单文件名，拒绝路径分隔符与 ..，防目录穿越
            if "/" in name or "\\" in name or ".." in name:
                self._send_json(HTTP_NOT_FOUND, {"error": "非法的下载地址"})
                return
            from src.domain.agent_installer import ALL_INSTALLER_DIRS
            for folder in ALL_INSTALLER_DIRS:
                candidate = folder / name
                if candidate.is_file() and candidate.stat().st_size > 0:
                    target = candidate
                    break
        if target is None:
            target = latest_installer()
        if target is None or not target.is_file():
            self._send_json(HTTP_NOT_FOUND,
                            {"error": "安装包暂不可用：请确认 app/installers/ 下有 exe 或设置 OV_AGENT_INSTALLER_DIR"})
            return
        size = target.stat().st_size
        start, end = 0, size - 1
        partial = False
        match = _RANGE_RE.match(self.headers.get("Range") or "")
        if match and (match.group(1) or match.group(2)):
            if match.group(1):
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else size - 1
            else:                                   # 后缀区间：bytes=-1024
                start = max(0, size - int(match.group(2)))
            if start >= size or start > end:
                self.send_response(HTTP_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            partial = True
        length = end - start + 1
        self.send_response(HTTP_PARTIAL_CONTENT if partial else HTTP_OK)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with target.open("rb") as stream:
            stream.seek(start)
            remaining = length
            while remaining > 0:
                chunk = stream.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _send_static(self, path: str) -> bool:
        """提供 web/ 下的静态资源（css/js）。只允许白名单后缀，杜绝路径穿越。"""
        suffix = Path(path).suffix.lower()
        content_type = STATIC_TYPES.get(suffix)
        if content_type is None:
            return False
        target = (WEB_DIR / Path(path).name).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            self._send_json(HTTP_NOT_FOUND, {"error": f"静态资源不存在 {path}"})
            return True
        self._send_file(target, content_type)
        return True

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise OVError(HTTP_BAD_REQUEST,
                          f"请求体过大（{length} 字节，上限 {MAX_BODY_BYTES}）")
        raw = self.rfile.read(length).decode("utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise OVError(HTTP_BAD_REQUEST, "请求体不是合法 JSON") from exc
        if not isinstance(payload, dict):
            raise OVError(HTTP_BAD_REQUEST, "请求体必须是 JSON 对象")
        return payload

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_index(self) -> None:
        """返回 index.html，并把资源版本占位符换成真实版本。

        资源 URL 带 ?v=<版本>：改了前端文件后浏览器必然重新拉取，
        不用再让人 Ctrl+F5。
        """
        index = WEB_DIR / "index.html"
        if not index.exists():
            self._send_json(HTTP_NOT_FOUND, {"error": "缺少前端首页 index.html"})
            return
        version = _asset_version(read_version()["version"])
        html = index.read_text(encoding="utf-8").replace("__ASSET_V__", version)
        data = html.encode("utf-8")
        self.send_response(HTTP_OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.exists():
            self._send_json(HTTP_NOT_FOUND, {"error": f"缺少前端文件 {path.name}"})
            return
        data = path.read_bytes()
        self.send_response(HTTP_OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        # 无构建步骤，前端改动必须立即生效；否则浏览器会拿旧 JS，
        # 出现「改了没反应、要 Ctrl+F5」的假故障。
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.end_headers()
        self.wfile.write(data)


def start_reconciler(client: OVClient) -> None:
    """后台定时补完「任务已结束但账本仍 pending」的记录。

    账本只在前端轮询 /api/distill/status 时更新，用户关掉页面后
    记录会永远卡在 pending（实测出现过一条停 3.5 小时的）。
    """
    def loop() -> None:
        while True:
            try:
                reconcile_pending(client, minutes=3)
            except Exception:
                pass
            time.sleep(120)

    threading.Thread(target=loop, daemon=True).start()


def _log(message: str, level: int = logging.INFO) -> None:
    """启动期日志同时写 stdout 与文件：容器里排障只能看到 stdout。

    level 用于让「缺表」这类必须处理的问题进 WARNING（历史故障就是被
    INFO 淹没、没人看到，最后页面 500 才暴露）。
    """
    line = f"[startup] {message}"
    print(line, flush=True)
    try:
        logging.getLogger("startup").log(level, message)
    except Exception:
        pass


def _tcp_probe(server_url: str, timeout: float = 8.0) -> str:
    """在发起真正请求前先探 OV 的 TCP 可达性。

    为什么要它：公司 OV 走内网域名，集群网络策略/DNS 一旦不通，
    httpx/urllib 的 90 秒超时 × 6 次重试会让启动静默卡住近 9 分钟，
    平台侧只会报「部署状态检查超时」。这里 8 秒内给出明确结论。
    """
    parsed = urllib.parse.urlsplit(server_url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not host:
        return f"server_url 无法解析出主机名：{server_url!r}"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return ""
    except OSError as exc:
        return f"连不上 {host}:{port}（{exc.__class__.__name__}: {exc}）"


def _auto_init_enabled() -> bool:
    return (os.environ.get("OV_DB_AUTO_INIT") or "").strip().lower() in {"1", "true", "yes", "on"}


# 启动时算出的 schema 诊断，供 /api/health 直接暴露（免 token 就能查）
DB_SCHEMA_DIAG: dict[str, Any] = {}


def _missing_tables() -> list[str]:
    """库里缺哪些表。查不到（如账号无权限）时返回空，避免误报。"""
    from src.core import schema

    return schema.missing_tables()


def _init_db(config: Any) -> str:
    """初始化连接池并校验 schema。返回空串表示就绪，否则返回可读原因。

    降级而不是退出：容器里退出会触发无限重启，而「页面能打开、health 说明原因」
    比 CrashLoopBackOff 好排查得多。

    `OV_DB_AUTO_INIT=1` 时，缺表/未初始化就在启动阶段跑一次建表（脚本幂等）。
    默认关闭：DDL 进启动路径需要建表权限，且并发启动时语义不如 initContainer 干净。
    但**无论是否开启，缺表都会以 WARNING 点名到表名**，并在 /api/health 暴露。
    """
    from src.core import schema as schema_mod

    if not config.db_url:
        return "缺少数据库连接：请设置环境变量 OV_DB_URL，或在 config.json 里填 db_url"
    try:
        db.configure(config.db_url)
        db.ping()
        version = db.schema_version()
        missing = _missing_tables()
        # 版本号够新不等于表齐全：功能迭代会往 schema 里加表。历史故障就是
        # 「版本号=1 说就绪，实际缺 project_decisions」，直到页面 500 才暴露。
        if (missing or version is None) and _auto_init_enabled():
            _log(f"检测到 schema 不完整（缺表 {len(missing)} 张、版本 {version}），"
                 "OV_DB_AUTO_INIT 已开启，开始补齐…")
            from scripts.init_db import apply_schema

            with db.connect() as conn:
                still = apply_schema(conn)
            schema_mod.invalidate()
            version = db.schema_version()
            missing = _missing_tables()
            if still:
                _log(f"补齐后仍缺表：{', '.join(still)}", logging.WARNING)
            else:
                _log(f"schema 已补齐：版本 {version}，表 {len(schema_mod.EXPECTED_TABLES)} 张")
    except Exception as exc:  # noqa: BLE001 - 统一转成启动期可展示的原因
        return f"数据库不可用：{exc}"

    if version is None:
        return ("数据库未初始化：请先执行 python scripts/init_db.py，"
                "或设置 OV_DB_AUTO_INIT=1 让服务启动时自动建表")

    diag = schema_mod.status(force=True)
    DB_SCHEMA_DIAG.update(diag)
    if diag["missing"]:
        _log(f"缺表告警：数据库缺少 {len(diag['missing'])} 张表 —— "
             f"{', '.join(diag['missing'])}；相关页面会报错。"
             "用 python scripts/init_db.py 补齐，"
             "或设 OV_DB_AUTO_INIT=1 让启动时自动建表", logging.WARNING)
    else:
        _log(f"数据库就绪：schema 版本 {version}，表 {diag['expected']} 张全部就位")
    return ""


def _setup_logging() -> None:
    """日志写 data/sync.log；目录写不进去就退到 stdout，绝不因此让进程起不来。

    K8s 里挂载卷会整个遮蔽镜像内的 /app/data（镜像里的 chmod 对卷无效），
    卷属主常是 root 而进程跑 uid=1000。为一个日志文件把服务打进
    CrashLoopBackOff 不划算：审计日志本身已对 OSError 静默降级，这里同样退化。
    """
    fmt = "%(asctime)s %(levelname)s %(name)s %(message)s"
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        handlers: list[logging.Handler] = [logging.FileHandler(DATA / "sync.log", encoding="utf-8")]
    except OSError as exc:
        uid = getattr(os, "getuid", lambda: "n/a")()
        print(f"[启动警告] 数据目录不可写：{DATA}（{exc.__class__.__name__}: {exc}）\n"
              f"  日志只写 stdout，审计日志与快照相关功能不可用；进程 uid={uid}。\n"
              f"  要落盘请让挂载卷对该 uid 可写：securityContext.fsGroup，"
              f"或在 initContainer 里 chown（镜像内的 chmod 会被挂载卷遮蔽）。", flush=True)
        handlers = [logging.StreamHandler()]
    logging.basicConfig(level=logging.INFO, format=fmt, handlers=handlers)


def main() -> None:
    config = load_config()
    _setup_logging()
    _log(f"服务端={config.server_url} 账号={config.account_id or '(自动)'} 数据目录={DATA}")

    # 先探 TCP：不通就降级启动（继续监听，health 返回明确原因），而不是静默卡 9 分钟
    unreachable = _tcp_probe(config.server_url)
    client = OVClient(config)
    client.startup_error = unreachable
    if unreachable:
        _log(f"警告：{unreachable}")
        _log("将以降级模式启动：HTTP 服务会监听，/api/health 返回 503 与上述原因")

    # 数据库：连不上 / 没建表也降级启动，让 health 把原因说清楚（容器里退出会变成 CrashLoop）
    db_error = _init_db(config)
    if db_error:
        _log(f"错误：{db_error}")
        client.startup_error = f"{client.startup_error}；{db_error}" if client.startup_error else db_error

    client.distill_store = DistillStore()
    store = ShareStore()
    team_store = TeamStore()
    team_service = TeamService(client, team_store, store)
    client.team_service = team_service
    client.share_service = ShareService(client, store, team_service)
    # 记忆代理：只存「期望态」（归属 / 版本 / 下发令牌 / 客户端状态），
    # 不存任何客户端密钥，见 src/domain/agentcfg.py 顶部说明
    client.agent_service = AgentService(client, AgentStore())
    account = admin_user = "?"
    if not unreachable:
        _log("解析账号与管理员身份…")
        try:
            account = client.resolve_account()
            _, admin_user = client.admin_key()
            _log(f"就绪：账号={account} 写入身份={admin_user}")
        except Exception as exc:
            client.startup_error = f"初始化 OV 身份失败：{exc}"
            _log(f"错误：{client.startup_error}")
            _log("将以降级模式启动：/api/health 返回 503 与上述原因")
    team_sync = TeamSyncService(
        client, team_store, TeamSyncStore(),
        concurrency=config.team_sync_concurrency,
        member_concurrency=config.team_sync_member_concurrency,
        min_idle_seconds=config.team_sync_min_idle_seconds,
        max_sessions=config.team_sync_max_sessions,
        max_messages=config.team_sync_max_messages,
        lease_seconds=config.team_sync_lease_seconds,
        mode=config.team_backflow_mode,
        copy_types=config.team_memcopy_types,
        copy_parallel=config.team_memcopy_parallel,
        copy_limit=config.team_memcopy_per_member_limit,
        copy_prune_batch=config.team_memcopy_prune_batch,
        copy_retention_days=config.team_memcopy_retention_days)
    client.team_sync_service = team_sync
    # 库不可用时不要起后台线程：它们会反复打库，日志被刷满且没有任何收益
    if not db_error:
        start_reconciler(client)
        start_scheduler(team_sync, config.team_sync_interval_seconds)
        init_tenant_scheduler(client)  # 租户记忆定时归集（默认关闭）
    else:
        _log("数据库不可用，跳过回流调度与租户定时归集")

    server = ConsoleServer((config.http_host, config.http_port), client)
    url = f"http://{config.http_host}:{config.http_port}/"
    print(f"OpenViking 共享记忆控制台已启动: {url}")
    print(f"服务端={config.server_url} 账号={account} 写入身份={admin_user} 共享区={config.publish_root}")
    print("按 Ctrl+C 停止。")
    # 容器里 python 是 PID 1，内核会忽略没有 handler 的 SIGTERM：
    # 不装这个 handler，K8s 删 Pod 会等满 grace 再 SIGKILL（退出码 137），可能打断正在写库的一轮。
    def _graceful(signum, _frame):
        print(f"\n收到信号 {signum}，正在退出…", flush=True)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _graceful)
    signal.signal(signal.SIGINT, _graceful)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()
        # 释放连接池；正在跑的事务由 psycopg 回滚
        db.close()
        print("已退出。", flush=True)


def _asset_version(base: str) -> str:
    """资源版本 = 应用版本 + web 目录最新修改时间。

    只用应用版本不够：开发时改了 js/css 但不发版，版本号不变，
    浏览器会一直用缓存的旧脚本，页面改了却点不动（踩过这个坑）。
    """
    try:
        stamps = [item.stat().st_mtime for item in WEB_DIR.iterdir()
                  if item.suffix in (".js", ".css", ".html")]
        return f"{base}-{int(max(stamps))}"
    except (OSError, ValueError):
        return base

if __name__ == "__main__":
    main()
