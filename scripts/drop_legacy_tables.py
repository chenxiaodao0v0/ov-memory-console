"""删除已下线功能遗留的表（幂等）。

目前只有一张：

  · `session_transfers` —— 「会话搬运」功能已整体删除（0.38.0），
    代码与建表语句都没了，但**已有部署的库里表还在**。这个脚本只做 DROP。

用法（容器内，DSN 由环境变量 OV_DB_URL 注入）：

    python scripts/drop_legacy_tables.py           # 只报告，不删
    python scripts/drop_legacy_tables.py --apply   # 真正 DROP

安全：只删下面 LEGACY_TABLES 里列出的表，且默认干跑；表不存在视为成功。
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import db                                       # noqa: E402

# 已下线功能遗留的表（功能删除时同步加到这里）
LEGACY_TABLES = ("session_transfers",)


def _exists(conn, table: str) -> bool:
    row = conn.execute(
        "SELECT count(*) AS n FROM pg_class WHERE relname = ?", (table,)).fetchone()
    return bool(row["n"])


def _count(conn, table: str) -> int:
    try:
        return int(conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"])
    except Exception:                                          # noqa: BLE001
        return -1


def main() -> int:
    parser = argparse.ArgumentParser(description="删除已下线功能遗留的表")
    parser.add_argument("--apply", action="store_true", help="真正执行 DROP（默认只报告）")
    args = parser.parse_args()

    dsn = os.environ.get("OV_DB_URL") or ""
    if not dsn:
        print("缺少 OV_DB_URL", file=sys.stderr)
        return 2
    db.configure(dsn)

    with db.connect() as conn:
        for table in LEGACY_TABLES:
            if not _exists(conn, table):
                print(f"  {table}: 不存在（无需处理）")
                continue
            rows = _count(conn, table)
            if not args.apply:
                print(f"  {table}: 存在，{rows} 行 —— 干跑，加 --apply 才删")
                continue
            conn.execute(f"DROP TABLE IF EXISTS {table}")
            print(f"  {table}: 已删除（原有 {rows} 行）")

    if not args.apply:
        print("（干跑结束；确认无误后加 --apply）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
