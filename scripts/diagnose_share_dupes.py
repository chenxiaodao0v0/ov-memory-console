"""诊断并清理共享账本里的重复记录。

背景（2026-12-01）：
- 团队共享入口已下线，所有共享只落 `resources/share/<user>`；
- 但历史上同一份记忆可能被「共享到全员区」和「共享到多个团队」各登记一次，
  旧版页面按空间过滤看不出问题，新版按人聚合后就会显示成「重复内容」。

两类问题：
1) **团队历史记录**：`team_id IS NOT NULL` 且仍生效——团队目录已删除，属悬空记录；
2) **真正重复**：同一 `(owner_user_id, src_uri, team_id)` 有多条生效记录
   （通常发生在唯一索引缺失的老库上）。

默认只读，不改数据。确认后加 `--apply` 才执行清理：
- 团队历史记录 → 标记 revoked（不删文件，文件本就不在团队目录了）；
- 重复组 → 保留最新一条，其余标记 revoked。

用法：
    python scripts/diagnose_share_dupes.py                  # 只诊断，看报告
    python scripts/diagnose_share_dupes.py --apply          # 执行清理
    python scripts/diagnose_share_dupes.py --dsn "postgresql://..."   # 指定库
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core import db                                  # noqa: E402


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+08:00")


def diagnose(dsn: str) -> dict:
    db.configure(dsn)
    report: dict = {"teams": [], "dupes": []}
    with db.connect() as conn:
        report["teams"] = conn.execute(
            "SELECT share_id, owner_user_id, share_uri, team_id, shared_at"
            " FROM shared_assets WHERE team_id IS NOT NULL AND status <> 'revoked'"
            " ORDER BY shared_at DESC").fetchall()
        report["dupes"] = conn.execute(
            "SELECT owner_user_id, src_uri,"
            " COALESCE(team_id, '') AS team_key, count(*) AS n"
            " FROM shared_assets WHERE status <> 'revoked'"
            " GROUP BY owner_user_id, src_uri, team_key HAVING count(*) > 1"
            " ORDER BY n DESC").fetchall()
        report["total_active"] = conn.execute(
            "SELECT count(*) AS n FROM shared_assets WHERE status <> 'revoked'"
        ).fetchone()["n"]
        report["total"] = conn.execute(
            "SELECT count(*) AS n FROM shared_assets").fetchone()["n"]
    return report


def apply_fix(dsn: str) -> dict:
    db.configure(dsn)
    now = _now()
    fixed = {"team_revoked": 0, "dupe_revoked": 0}
    with db.connect() as conn:
        # 1) 团队历史记录
        rows = conn.execute(
            "SELECT share_id FROM shared_assets"
            " WHERE team_id IS NOT NULL AND status <> 'revoked'").fetchall()
        for row in rows:
            conn.execute(
                "UPDATE shared_assets SET status = 'revoked', revoked_at = ? WHERE share_id = ?",
                (now, row["share_id"]))
            fixed["team_revoked"] += 1

        # 2) 重复组：保留最新，其余撤销
        groups = conn.execute(
            "SELECT owner_user_id, src_uri, COALESCE(team_id, '') AS team_key, count(*) AS n"
            " FROM shared_assets WHERE status <> 'revoked'"
            " GROUP BY owner_user_id, src_uri, team_key HAVING count(*) > 1").fetchall()
        for group in groups:
            keep = conn.execute(
                "SELECT share_id FROM shared_assets"
                " WHERE status <> 'revoked' AND owner_user_id = ? AND src_uri = ?"
                " AND COALESCE(team_id, '') = ? ORDER BY shared_at DESC, share_id DESC LIMIT 1",
                (group["owner_user_id"], group["src_uri"], group["team_key"])).fetchone()
            extra = conn.execute(
                "SELECT share_id FROM shared_assets"
                " WHERE status <> 'revoked' AND owner_user_id = ? AND src_uri = ?"
                " AND COALESCE(team_id, '') = ? AND share_id <> ?",
                (group["owner_user_id"], group["src_uri"], group["team_key"],
                 keep["share_id"])).fetchall()
            for row in extra:
                conn.execute(
                    "UPDATE shared_assets SET status = 'revoked', revoked_at = ? WHERE share_id = ?",
                    (now, row["share_id"]))
                fixed["dupe_revoked"] += 1
    return fixed


def main() -> int:
    parser = argparse.ArgumentParser(description="诊断/清理共享账本重复记录")
    parser.add_argument("--dsn", default=os.environ.get("OV_DB_URL", ""),
                        help="数据库 DSN，默认读 OV_DB_URL")
    parser.add_argument("--apply", action="store_true", help="执行清理（默认只诊断）")
    args = parser.parse_args()
    if not args.dsn:
        print("缺少 DSN：用 --dsn 传入，或设置 OV_DB_URL")
        return 2

    report = diagnose(args.dsn)
    print(f"共享记录：共 {report['total']} 条，生效 {report['total_active']} 条")
    print(f"\n[1] 团队历史记录（仍生效）：{len(report['teams'])} 条")
    for row in report["teams"][:20]:
        print(f"    {row['owner_user_id']:14} team={row['team_id']}  {row['share_uri']}")
    if len(report["teams"]) > 20:
        print(f"    … 另有 {len(report['teams']) - 20} 条")
    print(f"\n[2] 真正重复的 (owner, src_uri, team) 组：{len(report['dupes'])} 组")
    for row in report["dupes"][:20]:
        print(f"    {row['owner_user_id']:14} ×{row['n']}  "
              f"{row['src_uri'].rsplit('/', 1)[-1]}  team={row['team_key'] or '(全员)'}")

    if not args.apply:
        print("\n只诊断，未改动。确认后加 --apply 清理。")
        return 0

    fixed = apply_fix(args.dsn)
    print(f"\n已清理：团队历史记录撤销 {fixed['team_revoked']} 条，"
          f"重复记录撤销 {fixed['dupe_revoked']} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
