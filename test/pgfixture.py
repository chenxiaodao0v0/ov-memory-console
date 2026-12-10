"""测试用的 PostgreSQL 夹具。

存储层换成 PG 之后，单测需要一个真库。约定：

- 优先用 `OV_TEST_PG_DSN`；没配就从 `OV_DB_URL` 推导出一个**独立的测试库**。
- 测试库名固定 `ov_console_test`，不与业务库共用，避免 TRUNCATE 误伤真实数据。
- 首次运行时自动建库 + 建表；之后每次 `reset()` 清空并重置自增序列。

不在测试里插桩 SQLite：两种方言的差异正是这次改造的主要风险点，
用 SQLite 跑单测等于把风险点屏蔽掉。
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402

from src.core import db  # noqa: E402

TEST_DB_NAME = "ov_console_test"
SCHEMA_FILE = ROOT / "scripts" / "schema.pg.sql"

TABLES = (
    "shared_assets", "share_audit", "teams", "team_members", "team_sync",
    "memory_copy", "agent_members", "agent_clients", "agent_events",
    "distill_runs", "collect_batch", "collect_row", "compose_share_cases",
    "project_decisions",
)

_initialized = False


def _with_dbname(dsn: str, name: str) -> str:
    parts = urlsplit(dsn)
    return urlunsplit((parts.scheme, parts.netloc, f"/{name}", parts.query, parts.fragment))


def test_dsn() -> str:
    dsn = str(os.environ.get("OV_TEST_PG_DSN") or "").strip()
    if dsn:
        return dsn
    base = str(os.environ.get("OV_DB_URL") or "").strip()
    if not base:
        raise RuntimeError(
            "存储层单测需要 PostgreSQL：请设置 OV_TEST_PG_DSN，或设置 OV_DB_URL 让测试库自动派生"
        )
    return _with_dbname(base, TEST_DB_NAME)


def _split_statements(text: str) -> list[str]:
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("--")]
    return [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]


def _ensure_database(dsn: str) -> None:
    """连到同实例的 postgres 库，缺库就建。"""
    admin = _with_dbname(dsn, "postgres")
    with psycopg.connect(admin, autocommit=True, connect_timeout=5) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB_NAME,)
        ).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')


def setup() -> None:
    """全进程只做一次：建库、建表、初始化连接池。"""
    global _initialized
    if _initialized:
        return
    dsn = test_dsn()
    _ensure_database(dsn)
    db.configure(dsn)
    statements = _split_statements(SCHEMA_FILE.read_text(encoding="utf-8"))
    with db.connect() as conn:
        for stmt in statements:
            conn.execute(stmt)
        conn.execute(
            "INSERT INTO schema_version (version, applied_at) VALUES (1, 'test')"
            " ON CONFLICT (version) DO NOTHING"
        )
    _initialized = True


def reset() -> None:
    """清空所有业务表并重置自增。用例之间互相隔离。"""
    setup()
    with db.connect() as conn:
        conn.execute("TRUNCATE TABLE " + ", ".join(TABLES) + " RESTART IDENTITY")


def unique(prefix: str = "x") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"
