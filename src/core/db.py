"""PostgreSQL 连接统一入口。

平台已从 SQLite 切到 PostgreSQL，所有 store 共用这一处：

- **连接池**：psycopg_pool，不是「每次操作开一个连接」。20 人规模实测并发写峰值 4，
  池上限 8 留一倍余量；拿不到连接 10 秒内快速失败，不学 OV 那样卡 90 秒。
- **一个 `with` 块 = 一个事务**：正常退出提交，异常回滚。与原来 SQLite 的
  `with conn:` 语义一致，调用方写法不用改。
- **SQL 仍用 `?` 占位符**：这里统一转成 psycopg 的 `%s`。原因见 `to_pyformat`。

为什么不在 SQL 里直接写 %s：249 个占位符改起来没风险但没收益，而 SQL 里还有
字面量百分号（`memcopy` 的 `LIKE '%/memories/cases/%'`），psycopg 会把裸 `%`
当成占位符。一次转换同时解决「占位符」和「字面量百分号」两件事。
"""

from __future__ import annotations

import os
import re
import urllib.parse
from contextlib import contextmanager
from typing import Any, Iterable, Iterator

import psycopg
from psycopg import Connection
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DSN_ENV = "OV_DB_URL"
# 池大小与超时：拿连接最多等 10 秒；单条语句 30 秒（对齐原 SQLite 的 busy_timeout）
POOL_MIN = 1
POOL_MAX = 8
ACQUIRE_TIMEOUT_SECONDS = 10.0
CONNECT_TIMEOUT_SECONDS = 5.0
STATEMENT_TIMEOUT_MS = 30_000

# libpq keyword/value 形式的 `key=value`（value 可带引号）切分
_CONNINFO_TOKEN = re.compile(r"(\w+)\s*=\s*('(?:[^'\\]|\\.)*'|\S+)")

_pool: ConnectionPool | None = None
_dsn = ""


class DBError(RuntimeError):
    """数据库层错误（连接未初始化、schema 缺失等）。"""


def to_pyformat(sql: str) -> str:
    """`?` → `%s`，并把字面量 `%` 转义成 `%%`。

    **顺序不能反。** 先 `?` 后 `%` 会把刚生成的 `%s` 也转义成 `%%s`，
    参数全部错位；先 `%` 后 `?` 才是对的。

    反过来的另一个坑：`memcopy.py` 里有

        source_uri NOT LIKE '%/memories/cases/%'

    psycopg 的 pyformat 把裸 `%` 当占位符，不转义就报
    `not enough parameters for the query` —— 而且只在跑 prune 时发作，
    启动和大部分接口都测不到。`test/test_pg_storage.py` 里有专门用例锁死。
    """
    return sql.replace("%", "%%").replace("?", "%s")


def _connect_kwargs() -> dict[str, Any]:
    """连接参数。

    statement_timeout 走 libpq 的 `options`，不用 `configure` 回调 ——
    回调里执行 `SET` 会把连接留在 INTRANS 状态，池子直接判定连接不可用
    （"connection left in status INTRANS by configure function"）。
    """
    return {
        "row_factory": dict_row,
        "application_name": "ov-memory-console",
        "options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
    }


def configure(dsn: str) -> None:
    """初始化连接池。进程内只生效一次；换 DSN 需要重启（故意不提供热切）。"""
    global _pool, _dsn
    dsn = (dsn or "").strip()
    if not dsn:
        raise DBError("缺少数据库连接：请设置环境变量 OV_DB_URL，或在 config.json 里填 db_url")
    if _pool is not None:
        return
    # 先直连探一次再建池：池子初始化失败只会抛 PoolTimeout，真实原因被吞掉；
    # 而失败的池子还会在后台线程反复重连（日志刷屏 + close 卡 5 秒）。
    error = _probe_error(dsn)
    if error:
        raise DBError(f"连不上 PostgreSQL {_target_hint(dsn)}：{error}")
    _dsn = dsn
    pool = ConnectionPool(
        dsn,
        min_size=POOL_MIN,
        max_size=POOL_MAX,
        timeout=ACQUIRE_TIMEOUT_SECONDS,
        kwargs=_connect_kwargs(),
        open=False,
    )
    try:
        # wait=True：池子填不满就抛错，让启动期能 5 秒内给出「连不上 PG」
        pool.open(wait=True, timeout=CONNECT_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - 统一转成启动期可展示的原因
        pool.close()
        raise DBError(
            f"连接池初始化失败 {_target_hint(dsn)}：{type(exc).__name__}: {exc}"
        ) from exc
    _pool = pool


def _target_hint(dsn: str) -> str:
    """摘出 host:port/库（用户），**密码永不进日志**。

    直接用 libpq 自己的解析（`conninfo_to_dict`），不自己拆字符串：
    URI 形式里 libpq 按**第一个** `@` 切 userinfo，而 `urlsplit` 按最后一个切，
    两者对「密码里带 @」的字符串结论相反 —— 自己解析出来的 host 是对的，
    libpq 实际去连的却是另一台，提示反而把人带偏。

    也支持 libpq 的 keyword/value 形式（`host=... password=...`）——
    密码里有 `@ # % : /` 时用它最省事，完全不用编码。
    """
    if "host=" in dsn:
        # 畸形串（例如误写成 `postgresql://host=...`）：libpq 有时仍按 conninfo
        # 解析成功，而 URI 分支会把整段当库名，日志退化成 `?:5432/host=...`。
        # 这里一律走正则抽取，保证摘要至少是「能看懂的目标」。
        return _conninfo_hint(dsn)
    try:
        info = conninfo_to_dict(dsn)
    except Exception:  # noqa: BLE001 - 解析不了就退化成下面两种可读提示
        info = None
    if info:
        host = str(info.get("host", "?"))
        port = str(info.get("port", "5432"))
        if "@" in host or "@" in port:
            # 密码里的 @ 没编码时，libpq 会把「密码@主机:端口」整段塞进主机位，
            # 于是 host/port 里都可能夹着密码。这种情况一律不打原文，只给结论。
            return "（连接串解析异常：@ 未做 URL 编码，libpq 把密码当成了主机名）"
        if not port.isdigit():
            return "（DSN 无法解析：端口不是数字，或密码里的特殊字符需要 URL 编码）"
        return (f"{host}:{port}/{info.get('dbname', '?')}（用户 {info.get('user', '?')}）")
    if "://" not in dsn:
        return _conninfo_hint(dsn)
    try:
        parsed = urllib.parse.urlsplit(dsn)
        host = parsed.hostname or "?"
        port = parsed.port or 5432
        database = (parsed.path or "/").lstrip("/") or "?"
        user = urllib.parse.unquote(parsed.username or "") or "?"
    except ValueError:
        return "（DSN 无法解析，检查密码里的 @ : / 是否已做 URL 编码）"
    return f"{host}:{port}/{database}（用户 {user}）"


def _conninfo_hint(dsn: str) -> str:
    """keyword/value 连接串的摘要（同样不碰 password）。"""
    parts: dict[str, str] = {}
    for key, value in _CONNINFO_TOKEN.findall(dsn):
        parts[key.lower()] = value.strip("'\"")
    return (f"{parts.get('host', '?')}:{parts.get('port', '5432')}/"
            f"{parts.get('dbname', '?')}（用户 {parts.get('user', '?')}）")


def _probe_error(dsn: str) -> str:
    """直连一次，拿 libpq 的真实错误文本。

    池子初始化超时只抛 `PoolTimeout: pool initialization incomplete after
    5.0 sec`，把真正的原因（域名解析失败 / 端口不通 / 认证失败 / 要求 SSL）
    吞掉了，平台上就只能看到一句「连不上 PostgreSQL」，等于没信息。
    """
    try:
        with psycopg.connect(dsn, connect_timeout=int(CONNECT_TIMEOUT_SECONDS)) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:  # noqa: BLE001 - 探针只为拿到可读原因
        return f"{type(exc).__name__}: {exc}"
    return ""


def close() -> None:
    """进程退出前释放池子。"""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def dsn() -> str:
    return _dsn or str(os.environ.get(DSN_ENV) or "").strip()


class Conn:
    """把 psycopg 连接包装成 sqlite3.Connection 的最小可用子集。

    只提供 store 层真正用到的三个方法：execute / executemany / cursor。
    行是 dict（`dict_row`），所以 `row["col"]`、`dict(row)`、`row.keys()` 都能用；
    **按下标取值（`row[0]`）不可用**，全代码只有两处，已改成列名。
    """

    __slots__ = ("_conn",)

    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, args: Iterable[Any] = ()) -> Any:
        converted = to_pyformat(sql)
        _guard_placeholders(converted, args, sql)
        return self._conn.execute(converted, tuple(args))

    def executemany(self, sql: str, seq: Iterable[Iterable[Any]]) -> Any:
        rows = [tuple(item) for item in seq]
        if not rows:
            # psycopg 的 executemany 不喜欢空序列；批量落账在「本轮无产物」时就是空
            return _EmptyCursor()
        # psycopg3 的 executemany 在游标上，不在连接上（与 sqlite3 不同）
        cursor = self._conn.cursor()
        cursor.executemany(to_pyformat(sql), rows)
        return cursor

    def cursor(self) -> Any:  # 供少量需要显式游标的脚本使用
        return self._conn.cursor()

    def execute_returning_id(self, sql: str, args: Iterable[Any] = ()) -> int:
        """替代 SQLite 的 `cursor.lastrowid`。"""
        row = self.execute(sql, args).fetchone()
        if not row:
            raise DBError("INSERT ... RETURNING 没有返回行")
        return int(row["id"])


class _EmptyCursor:
    """executemany 空序列时的占位游标（只有 rowcount 会被读到）。"""

    rowcount = 0

    def fetchone(self) -> None:
        return None

    def fetchall(self) -> list[Any]:
        return []


def _guard_placeholders(converted: str, args: Iterable[Any], original: str) -> None:
    """占位符数量与参数数量对不上时，给出能看懂的报错。

    不做这层的话，psycopg 只回一句 `the query has 2 placeholders but 3 parameters
    were passed`，而报错处往往是一个 f-string 拼出来的 SQL，很难定位。
    """
    try:
        expected = len(args)  # type: ignore[arg-type]
    except TypeError:
        return
    found = converted.count("%s")
    if found != expected:
        raise DBError(
            f"占位符数量不匹配：SQL 有 {found} 个 %s，传了 {expected} 个参数；SQL 片段：{original[:160]!r}"
        )


def configured() -> bool:
    """连接池是否已初始化。单元测试/脚本没配库时，调用方据此跳过台账写入。"""
    return _pool is not None


@contextmanager
def connect() -> Iterator[Conn]:
    """开一个事务：正常退出提交，异常回滚，连接归还池子。"""
    if _pool is None:
        raise DBError("数据库未初始化：请先调用 db.configure(dsn)")
    with _pool.connection() as conn:
        with conn.transaction():
            yield Conn(conn)


def ping() -> None:
    """启动期探测：连不上会抛 DBError。"""
    with connect() as conn:
        conn.execute("SELECT 1")


def schema_version() -> int | None:
    """读 schema 版本；表不存在返回 None（由启动流程转成明确提示）。"""
    try:
        with connect() as conn:
            row = conn.execute("SELECT max(version) AS version FROM schema_version").fetchone()
    except Exception:  # noqa: BLE001 - 表不存在时 psycopg 抛 UndefinedTable
        return None
    if not row or row["version"] is None:
        return None
    return int(row["version"])
