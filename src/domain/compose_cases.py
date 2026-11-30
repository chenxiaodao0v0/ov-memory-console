"""案例 → 已分享文档的对应关系。

为什么要单独记：发布出去的是**重新生成的文档**（`resources/share/<user>/_distilled/<title>.md`），
不是案例原文，账本里 `shared_assets.src_uri` 记的是那份文档。想给案例列表标「已分享」，
就得额外存一条 (bundle_id → 案例 URI)。

表在首次写入时懒创建（幂等 DDL），老库不用迁移。
"""

from __future__ import annotations

from typing import Any

from src.core import db

TABLE = "compose_share_cases"


def _ensure_table() -> None:
    """懒建表：老库也能用，不必先跑迁移脚本。"""
    with db.connect() as conn:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                bundle_id  text PRIMARY KEY,
                user_id    text NOT NULL,
                case_uri   text NOT NULL,
                created_at text NOT NULL
            )
            """)
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS ix_{TABLE}_user ON {TABLE} (user_id)")


def remember(user: str, bundle_id: str, case_uri: str) -> None:
    """记一条「这个案例生成了这个 bundle」。同 bundle 重复写按覆盖处理。"""
    if not user or not bundle_id or not case_uri:
        return
    _ensure_table()
    from src.domain.share import utc_now

    with db.connect() as conn:
        conn.execute(
            f"""
            INSERT INTO {TABLE} (bundle_id, user_id, case_uri, created_at)
            VALUES (?,?,?,?)
            ON CONFLICT (bundle_id) DO UPDATE SET
                user_id = excluded.user_id, case_uri = excluded.case_uri
            """,
            (bundle_id, user, case_uri, utc_now()))


def shared_case_uris(user: str) -> set[str]:
    """该用户当前**生效中**的分享所对应的案例 URI 集合。"""
    if not user:
        return set()
    _ensure_table()
    with db.connect() as conn:
        rows = conn.execute(
            f"""
            SELECT DISTINCT m.case_uri AS case_uri
              FROM {TABLE} m
              JOIN shared_assets s ON s.sync_policy = m.bundle_id
             WHERE m.user_id = ? AND s.status <> 'revoked'
            """,
            (user,)).fetchall()
    return {str(row["case_uri"]) for row in rows if row.get("case_uri")}


def shared_bundle_for(user: str, case_uri: str) -> str:
    """这个案例最近一次生成、且仍然生效的 bundle id（没有返回空串）。"""
    if not user or not case_uri:
        return ""
    _ensure_table()
    with db.connect() as conn:
        row = conn.execute(
            f"""
            SELECT m.bundle_id AS bundle_id
              FROM {TABLE} m
              JOIN shared_assets s ON s.sync_policy = m.bundle_id
             WHERE m.user_id = ? AND m.case_uri = ? AND s.status <> 'revoked'
             ORDER BY m.created_at DESC LIMIT 1
            """,
            (user, case_uri)).fetchone()
    return str(row["bundle_id"]) if row else ""


def forget(bundle_id: str) -> None:
    """撤回整包时清掉映射（案例列表的徽章要跟着消失）。"""
    if not bundle_id:
        return
    _ensure_table()
    with db.connect() as conn:
        conn.execute(f"DELETE FROM {TABLE} WHERE bundle_id = ?", (bundle_id,))
