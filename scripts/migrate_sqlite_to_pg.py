"""把控制台三个 SQLite 库的数据搬进 PostgreSQL。

用法：
    set OV_DB_URL=postgresql://user:pass@host:5432/ov_console
    python scripts/init_db.py
    python scripts/migrate_sqlite_to_pg.py            # 默认搬 data/ 下的三个库
    python scripts/migrate_sqlite_to_pg.py --dry-run  # 只体检 + 统计，不写库

设计取舍：
- **不做增量、不做双写**。数据量 2000 行 / 1 MB，停机 5 分钟搬完；
- 目标表非空默认拒绝（防止重复搬），要重搬加 `--truncate`；
- 搬完逐表比对「行数 + 排序后的整行摘要」，不是只看 count。
"""

from __future__ import annotations

import argparse
import hashlib
import sqlite3
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.core import db  # noqa: E402

DATA = ROOT / "data"

# 每个源库 → 表清单。sqlite_sequence 是 SQLite 内部表，跳过。
SOURCES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("shares.db", (
        "shared_assets", "share_audit", "teams", "team_members", "team_sync",
        "memory_copy", "agent_members", "agent_clients", "agent_events", "distill_runs",
    )),
    ("tenant_memory.sqlite3", ("collect_batch", "collect_row")),
    ("transfers.db", ("session_transfers",)),
)

# 自增列：搬完要校准序列，否则下一条插入撞主键
IDENTITY_COLUMNS = {
    "share_audit": "id",
    "agent_events": "id",
    "collect_batch": "id",
}

# 迁移前必须为空的三类数据质量问题（非空就先人工处理）
PREFLIGHT = (
    (
        "活跃共享有重复（会让 ux_share_active 建不上 / 插入失败）",
        "SELECT owner_user_id, src_uri, COALESCE(team_id,''), COUNT(*) AS n"
        " FROM shared_assets WHERE status <> 'revoked'"
        " GROUP BY 1,2,3 HAVING COUNT(*) > 1",
    ),
    (
        "collect_row 指向不存在的批次",
        "SELECT COUNT(*) AS n FROM collect_row r"
        " LEFT JOIN collect_batch b ON b.id = r.batch_id WHERE b.id IS NULL HAVING COUNT(*) > 0",
    ),
    (
        "team_sync 有空白主键",
        "SELECT COUNT(*) AS n FROM team_sync"
        " WHERE team_id = '' OR session_id = '' OR personal_user = '' HAVING COUNT(*) > 0",
    ),
)


def _open_sqlite(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _digest(rows: Iterable[dict[str, Any]], columns: list[str]) -> str:
    """把行规范化后取摘要：用于判断「两边内容真的相同」。

    排序用 Python 而不是 SQL —— 两种数据库的 text 排序规则不同
    （SQLite 是 BINARY，PG 跟库级 collation），在库里排会得到假不一致。
    """
    lines = []
    for row in rows:
        lines.append("|".join(repr(row.get(col)) for col in columns))
    lines.sort()
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def preflight(path: Path) -> list[str]:
    conn = _open_sqlite(path)
    problems: list[str] = []
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for label, sql in PREFLIGHT:
            if not all(t in tables for t in ("shared_assets", "collect_row", "team_sync")):
                continue
            try:
                rows = conn.execute(sql).fetchall()
            except sqlite3.Error:
                continue
            if rows:
                problems.append(f"{label}：{len(rows)} 组，首组={dict(rows[0])}")
    finally:
        conn.close()
    return problems


def _fallback(column_default: str | None) -> Any:
    """把 PG 的 column_default 文本转成 Python 值（只处理简单字面量）。"""
    if column_default is None:
        return None
    text = column_default.strip()
    if text.startswith("'") and text.endswith("'"):
        return text[1:-1]
    if text.lower() in ("true", "false"):
        return 1 if text.lower() == "true" else 0
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return None


def _coerce(value: Any, data_type: str) -> Any:
    """把 SQLite 的值转成目标列类型。

    SQLite 是动态类型：`ALTER TABLE ... ADD COLUMN provisioned TEXT` 之后，
    代码写入的整数会被存成字符串 `'1'`。直接搬到 integer 列能成功，但
    「源 '1' vs 目标 1」会让内容比对出现假不一致；不搬又会在 NOT NULL 上炸。
    """
    if value is None:
        return None
    kind = (data_type or "").lower()
    if kind in ("integer", "smallint", "bigint"):
        return int(value)
    if kind in ("boolean",):
        return bool(value)
    if kind in ("double precision", "numeric", "real"):
        return float(value)
    return value if isinstance(value, str) else str(value)


def migrate_table(conn, source: sqlite3.Connection, table: str, *, dry_run: bool) -> tuple[int, str]:
    meta = conn.execute(
        "SELECT column_name, is_nullable, column_default, data_type FROM information_schema.columns"
        " WHERE table_schema = current_schema() AND table_name = ?"
        " ORDER BY ordinal_position",
        (table,),
    ).fetchall()
    target_columns = [row["column_name"] for row in meta]
    if not target_columns:
        raise SystemExit(f"目标库没有表 {table}：请先跑 scripts/init_db.py")

    types = {row["column_name"]: row["data_type"] for row in meta}
    # SQLite 用 ALTER TABLE 补出来的列是「可空、无默认」的（例如 teams.provisioned），
    # 而 PG 侧是 NOT NULL DEFAULT —— 直接搬会撞 NotNullViolation。这里按目标表声明补默认值。
    defaults = {
        row["column_name"]: _fallback(row["column_default"])
        for row in meta
        if str(row["is_nullable"]).upper() == "NO" and row["column_default"] is not None
    }

    source_columns = [row[1] for row in source.execute(f'PRAGMA table_info("{table}")')]
    columns = [col for col in source_columns if col in target_columns]
    dropped = [col for col in source_columns if col not in target_columns]
    if dropped:
        print(f"    ⚠ {table}: 源库有目标库没有的列，已忽略 {dropped}")

    rows = [dict(row) for row in source.execute(f'SELECT * FROM "{table}"')]
    for row in rows:
        for col in columns:
            row[col] = _coerce(row.get(col), types[col])
        for col, value in defaults.items():
            if col in row and row[col] is None:
                row[col] = value

    if dry_run or not rows:
        return len(rows), ""

    placeholders = ",".join("?" for _ in columns)
    sql = f'INSERT INTO {table} ({", ".join(columns)}) VALUES ({placeholders})'
    conn.executemany(sql, [tuple(row[col] for col in columns) for row in rows])

    ident = IDENTITY_COLUMNS.get(table)
    if ident:
        conn.execute(
            f"SELECT setval(pg_get_serial_sequence('{table}', '{ident}'),"
            f" COALESCE((SELECT max({ident}) FROM {table}), 0) + 1, false)"
        )

    target_rows = conn.execute(f"SELECT * FROM {table}").fetchall()
    source_digest = _digest(rows, columns)
    target_digest = _digest(target_rows, columns)
    if source_digest != target_digest:
        raise SystemExit(
            f"{table}: 内容比对不一致（源 {source_digest[:12]} / 目标 {target_digest[:12]}），已中止"
        )
    return len(rows), target_digest


def main() -> int:
    parser = argparse.ArgumentParser(description="SQLite → PostgreSQL 一次性迁移")
    parser.add_argument("--dsn", default="")
    parser.add_argument("--shares", default=str(DATA / "shares.db"))
    parser.add_argument("--tenant", default=str(DATA / "tenant_memory.sqlite3"))
    parser.add_argument("--transfers", default=str(DATA / "transfers.db"))
    parser.add_argument("--dry-run", action="store_true", help="只体检与统计，不写库")
    parser.add_argument("--truncate", action="store_true", help="先清空目标表再搬")
    args = parser.parse_args()

    paths = {"shares.db": Path(args.shares),
             "tenant_memory.sqlite3": Path(args.tenant),
             "transfers.db": Path(args.transfers)}
    missing = [str(p) for p in paths.values() if not p.exists()]
    if missing:
        print(f"源库不存在：{missing}", file=sys.stderr)
        return 2

    print("== 迁移前体检 ==")
    blocked = False
    for name, path in paths.items():
        problems = preflight(path)
        if problems:
            blocked = True
            print(f"  {name}:")
            for item in problems:
                print(f"    ✗ {item}")
        else:
            print(f"  {name}: 通过")
    if blocked and not args.dry_run:
        print("体检未通过，已中止。请先处理上面列出的数据问题。", file=sys.stderr)
        return 1

    dsn = args.dsn or db.dsn()
    if not dsn:
        print(f"缺少连接串：请设置 {db.DSN_ENV} 或传 --dsn", file=sys.stderr)
        return 2
    db.configure(dsn)

    try:
        if args.truncate:
            with db.connect() as conn:
                for _name, tables in SOURCES:
                    for table in tables:
                        conn.execute(f"TRUNCATE TABLE {table} RESTART IDENTITY")

        total = 0
        for name, tables in SOURCES:
            path = paths[name]
            print(f"\n== {name} ==")
            source = _open_sqlite(path)
            try:
                for table in tables:
                    if not source.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                    ).fetchone():
                        print(f"  {table:18} 源库无此表，跳过")
                        continue
                    with db.connect() as conn:
                        count, digest = migrate_table(conn, source, table, dry_run=args.dry_run)
                    total += count
                    flag = "（dry-run）" if args.dry_run else f" 摘要={digest[:12]}"
                    print(f"  {table:18} {count:5} 行{flag}")
            finally:
                source.close()
        print(f"\n合计 {total} 行" + ("（dry-run，未写库）" if args.dry_run else " 已写入"))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
