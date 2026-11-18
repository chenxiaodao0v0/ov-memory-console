"""SQLite 连接统一入口。

四个 store（teams / share / teamsync / memcopy）共用一个库文件，都是「开连接 → 干完 → 关」的短事务。
如果不统一 timeout 与 WAL，高频写入时会互相 `database is locked`；而且 Windows 下
`with sqlite3.Connection` 只提交不关闭，会一直握着库文件。

约定：timeout 30 秒 + busy_timeout 30 秒（WAL 下读不阻塞写，等锁主要是等写事务），
连接用完必须关闭。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

BUSY_TIMEOUT_MS = 30_000
CONNECT_TIMEOUT_SECONDS = 30.0


@contextmanager
def connect(path: str, *, row_factory: Any = None) -> Iterator[sqlite3.Connection]:
    """开一个短连接：WAL + busy_timeout，退出时提交并关闭。"""
    conn = sqlite3.connect(path, timeout=CONNECT_TIMEOUT_SECONDS)
    if row_factory is not None:
        conn.row_factory = row_factory
    try:
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA journal_mode=WAL")   # 幂等；WAL 下读不阻塞写
        with conn:
            yield conn
    finally:
        conn.close()
