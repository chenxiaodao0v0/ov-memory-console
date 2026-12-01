"""建表 / 升级 schema。

用法：
    set OV_DB_URL=postgresql://user:pass@host:5432/ov_console
    python scripts/init_db.py
    python scripts/init_db.py --dsn postgresql://... --print-only

为什么不在应用启动时建表：
生产库账号通常只有 DML 权限；而且这是 5 个 store 共用一套表，谁先启动谁建表的
并发语义很脏。DDL 由一个明确的管理动作执行一次，应用只校验版本。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.core import db  # noqa: E402

SCHEMA_FILE = ROOT / "scripts" / "schema.pg.sql"
SCHEMA_VERSION = 1

EXPECTED_TABLES = (
    "schema_version", "shared_assets", "share_audit", "teams", "team_members",
    "team_sync", "memory_copy", "agent_members", "agent_clients", "agent_events",
    "distill_runs", "collect_batch", "collect_row", "compose_share_cases",
    "project_decisions",
)


def split_statements(text: str) -> list[str]:
    """按分号切语句。

    够用即可：这份 DDL 里没有函数体、没有 DO 块、没有字符串里的分号，
    所以「去掉整行注释后按 `;` 切」是安全的。将来真要放函数进去，
    得换 psycopg 的简单查询协议或改用迁移工具。
    """
    lines = [ln for ln in text.splitlines() if not ln.strip().startswith("--")]
    body = "\n".join(lines)
    return [stmt.strip() for stmt in body.split(";") if stmt.strip()]


def apply_schema(conn) -> list[str]:
    """在**已打开**的连接上建表并写版本；返回缺失的表名（空列表 = 全部就位）。

    单独抽出来是给应用侧的 `OV_DB_AUTO_INIT=1` 用：那条路径不能调 main()，
    否则 main() 末尾的 db.close() 会把应用自己的连接池关掉。
    """
    statements = split_statements(SCHEMA_FILE.read_text(encoding="utf-8"))
    for stmt in statements:
        conn.execute(stmt)
    conn.execute(
        "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)"
        " ON CONFLICT (version) DO NOTHING",
        (SCHEMA_VERSION, _now_text()),
    )
    rows = conn.execute(
        "SELECT table_name AS name FROM information_schema.tables"
        " WHERE table_schema = current_schema() ORDER BY table_name"
    ).fetchall()
    present = [row["name"] for row in rows]
    return [name for name in EXPECTED_TABLES if name not in present]


def main() -> int:
    parser = argparse.ArgumentParser(description="建表并写入 schema 版本")
    parser.add_argument("--dsn", default=os.environ.get(db.DSN_ENV, ""), help="PostgreSQL 连接串")
    parser.add_argument("--print-only", action="store_true", help="只打印语句，不连库")
    args = parser.parse_args()

    statements = split_statements(SCHEMA_FILE.read_text(encoding="utf-8"))
    print(f"schema 文件：{SCHEMA_FILE.name}，共 {len(statements)} 条语句")
    if args.print_only:
        for index, stmt in enumerate(statements, 1):
            print(f"--- [{index}] {stmt.splitlines()[0][:100]}")
        return 0

    if not args.dsn:
        print(f"缺少连接串：请设置 {db.DSN_ENV} 或传 --dsn", file=sys.stderr)
        return 2

    db.configure(args.dsn)
    try:
        with db.connect() as conn:
            missing = apply_schema(conn)
            rows = conn.execute(
                "SELECT table_name AS name FROM information_schema.tables"
                " WHERE table_schema = current_schema() ORDER BY table_name"
            ).fetchall()
        present = [row["name"] for row in rows]
        print(f"已建表 {len(present)} 张：{', '.join(present)}")
        if missing:
            print(f"缺少表：{missing}", file=sys.stderr)
            return 1
        print(f"schema 版本：{db.schema_version()}")
        return 0
    finally:
        db.close()


def _now_text() -> str:
    from datetime import datetime, timedelta, timezone

    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


if __name__ == "__main__":
    raise SystemExit(main())
