"""PostgreSQL 连通性与权限自检。

用法（三种来源，优先级从高到低）：

    python scripts/check_pg.py --dsn "postgresql://user:pass@host:5432/db"
    set OV_DB_URL=postgresql://...            && python scripts/check_pg.py
    # 或者把连接串写进 data/.pg-dsn（单行，data/ 已在 .gitignore 里）
    python scripts/check_pg.py

它只做只读检查，**不建表、不写任何数据**。用来在动手之前回答四个问题：

1. 这台机器能不能连到实例（版本 / 当前用户 / 当前库）
2. 库的字符集是不是 UTF8（`viking://` 中文路径依赖它）
3. 当前账号有没有 `public` schema 的 CREATE 权限（决定建表是自动还是找 DBA）
4. 库里现在有没有表、schema 版本是多少（判断是空库还是已初始化）

退出码：0 正常 / 2 没配置 / 3 连不上 / 4 权限不足。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DSN_FILE = ROOT / "data" / ".pg-dsn"

_PASSWORD_RE = re.compile(r"(://[^:/@\s]+:)([^@\s]*)(@)")


def mask(text: str) -> str:
    """错误信息里把密码打码——异常文本常带完整连接串。"""
    return _PASSWORD_RE.sub(r"\1***\3", str(text))


def resolve_dsn(value: str) -> str:
    if value:
        return value.strip()
    env = str(os.environ.get("OV_DB_URL") or "").strip()
    if env:
        return env
    if DSN_FILE.exists():
        return DSN_FILE.read_text(encoding="utf-8").strip()
    return ""


def describe_dsn(dsn: str) -> str:
    """只回显结构，不回显密码，便于确认复制有没有漏段。"""
    safe = mask(dsn)
    has_at = "@" in dsn
    return f"{safe}    （是否含 @：{'是' if has_at else '否，可能少了 @主机名'}）"


def main() -> int:
    parser = argparse.ArgumentParser(description="PostgreSQL 连通性与权限自检")
    parser.add_argument("--dsn", default="", help="连接串；留空则读 OV_DB_URL 或 data/.pg-dsn")
    args = parser.parse_args()

    dsn = resolve_dsn(args.dsn)
    if not dsn:
        print(f"[未配置] 请设置 OV_DB_URL、传 --dsn，或写入 {DSN_FILE}", file=sys.stderr)
        return 2

    print(f"连接串：{describe_dsn(dsn)}")

    try:
        import psycopg
    except ImportError:
        print("[缺少驱动] 请先 pip install \"psycopg[binary]\"", file=sys.stderr)
        return 2

    try:
        conn = psycopg.connect(dsn, connect_timeout=8, application_name="ov-console-check")
    except Exception as exc:  # noqa: BLE001 - 统一转成可读结论
        print(f"[连不上] {type(exc).__name__}: {mask(exc)}", file=sys.stderr)
        return 3

    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT version(), current_user, current_database()")
                version, user, database = cur.fetchone()
                print(f"\n版本    ：{version.split(',')[0]}")
                print(f"当前用户：{user}")
                print(f"当前库  ：{database}")

                cur.execute("SELECT pg_encoding_to_char(encoding), datcollate FROM pg_database WHERE datname = current_database()")
                encoding, collate = cur.fetchone()
                print(f"字符集  ：{encoding} / {collate}")
                if encoding.upper() != "UTF8":
                    print("  ⚠ 不是 UTF8，中文路径会插入失败", file=sys.stderr)

                cur.execute("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'public'")
                owner = (cur.fetchone() or ["?"])[0]
                cur.execute("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
                can_create = bool(cur.fetchone()[0])
                print(f"public 属主：{owner}")
                print(f"建表权限：{'有（initContainer 可自动建表）' if can_create else '没有（需 DBA 执行 schema.pg.sql）'}")

                cur.execute("SHOW TimeZone")
                print(f"会话时区：{cur.fetchone()[0]}")

                cur.execute(
                    "SELECT table_name FROM information_schema.tables"
                    " WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                    " ORDER BY table_name"
                )
                tables = [row[0] for row in cur.fetchall()]
                print(f"\n已有表（{len(tables)}）：{', '.join(tables) if tables else '（空库）'}")

                if "schema_version" in tables:
                    cur.execute("SELECT version, applied_at FROM schema_version ORDER BY version DESC LIMIT 1")
                    row = cur.fetchone()
                    print(f"schema 版本：{row[0]}（{row[1]}）")
                else:
                    print("schema 版本：无（还没建表）")
    finally:
        conn.close()

    print("\n结论：实例可达。", end="")
    print("表已就绪。" if can_create and tables else ("账号有建表权限，可以直接跑 init_db.py。" if can_create else "但账号没有建表权限，需要 DBA 执行 scripts/schema.pg.sql。"))
    return 0 if can_create else 4


if __name__ == "__main__":
    raise SystemExit(main())
