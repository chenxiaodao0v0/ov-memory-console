"""数据库 schema 的单一事实源：表清单从 DDL 解析，缺表可检测。

**为什么要有这个模块**：之前 `EXPECTED_TABLES` 手写在 `scripts/init_db.py`，
`schema.pg.sql` 又会加表 —— 两处靠人记得同步。`project_decisions`、
`compose_share_cases` 都是"加了表但没进清单/没升版本"的状态，于是：
版本号说"就绪"，实际缺表，页面 500（`UndefinedTable`）。

现在：
- **表清单 = DDL 里 CREATE TABLE 的名字**（自动，不可能漂移）；
- `SCHEMA_VERSION` 只增不减，加表必须递增（有测试守着）；
- `missing_tables()` 供启动校验与 /api/health 共用。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from src.core import db
from src.core.cache import TTLCache

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_FILE = ROOT / "scripts" / "schema.pg.sql"

# 每次往 schema.pg.sql 加表/改列都要 +1（不是"重启就好了"）。
# 版本号本身不参与建表判断（建表走 IF NOT EXISTS），它用于「这个库是什么年代建的」。
SCHEMA_VERSION = 2

_CREATE_TABLE = re.compile(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+(\w+)", re.I)


def expected_tables() -> tuple[str, ...]:
    """DDL 里声明的全部表名（按出现顺序）。读不到文件时返回空元组。"""
    try:
        text = SCHEMA_FILE.read_text(encoding="utf-8")
    except OSError:
        return ()
    # 去掉整行注释，避免被注释里的示例误命中
    body = "\n".join(line for line in text.splitlines()
                     if not line.strip().startswith("--"))
    return tuple(dict.fromkeys(_CREATE_TABLE.findall(body)))


EXPECTED_TABLES = expected_tables()


def missing_tables(conn: Any = None) -> list[str]:
    """库里缺哪些表。查询失败（如账号无权限）返回空，避免误报阻断启动。"""
    expected = EXPECTED_TABLES
    if not expected:
        return []
    try:
        if conn is not None:
            rows = conn.execute(
                "SELECT table_name AS name FROM information_schema.tables"
                " WHERE table_schema = current_schema()").fetchall()
        else:
            with db.connect() as owned:
                rows = owned.execute(
                    "SELECT table_name AS name FROM information_schema.tables"
                    " WHERE table_schema = current_schema()").fetchall()
    except Exception:                                        # noqa: BLE001
        return []
    present = {row["name"] for row in rows}
    return [name for name in expected if name not in present]


# health 探针可能每几秒一次，30 秒内复用同一个结论足够（加表不会这么频繁）
_STATUS_TTL_SECONDS = 30.0
_status_cache = TTLCache(_STATUS_TTL_SECONDS, maxsize=2, name="schema.status")
_STATUS_KEY = "status"


def _copy(snapshot: dict[str, Any]) -> dict[str, Any]:
    """浅拷贝不够：missing 是 list，直接返回会让调用方改坏缓存。"""
    return {**snapshot, "missing": list(snapshot.get("missing") or [])}


def status(*, force: bool = False) -> dict[str, Any]:
    """给启动日志与 /api/health 用的快照（短 TTL 缓存，避免探针压库）。"""
    if not force:
        hit = _status_cache.get(_STATUS_KEY)
        if hit is not None:
            return _copy(hit)
    missing = missing_tables()
    snapshot = {
        "version": db.schema_version(),
        "expected": len(EXPECTED_TABLES),
        "missing": missing,
        "ok": not missing,
    }
    _status_cache.set(_STATUS_KEY, snapshot)
    return _copy(snapshot)


def invalidate() -> None:
    """建表/迁移后作废缓存（init_db 与自动补齐路径调用）。"""
    _status_cache.clear()


__all__ = ["EXPECTED_TABLES", "SCHEMA_FILE", "SCHEMA_VERSION", "expected_tables",
           "invalidate", "missing_tables", "status"]
