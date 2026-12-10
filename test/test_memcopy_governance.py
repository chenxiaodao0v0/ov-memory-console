"""团队记忆治理：合并、删除传播、水位、墓碑、上限淘汰的单元测试。

全部用假 client，不碰真实 OpenViking；但需要一个可连的 PostgreSQL：

    set OV_DB_URL=postgresql://...
    python -m unittest discover -s test -v

测试库由 test/pgfixture.py 自动建（`ov_console_test`），不会碰业务库。
"""

from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgfixture                                            # noqa: E402
from src.core.ovclient import OVError                      # noqa: E402
from src.domain.memcopy import (                          # noqa: E402
    MemoryCopyService, MemoryCopyStore, merge_ops,
)

TEAM = SimpleNamespace(team_id="t1", name="研发团队", memory_user="TeamRD", slug="team-1")
SRC_A = "viking://user/TeamRD/memories/experiences/a.md"
SRC_B = "viking://user/TeamRD/memories/experiences/b.md"
SRC_C = "viking://user/TeamRD/memories/experiences/c.md"
SRC_CASE = "viking://user/TeamRD/memories/cases/x.md"


class FakeClient:
    """只实现复制用到的最小面：写文件、删文件、按成员取 key。"""

    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.deleted: list[str] = []
        self.team_files: set[str] = set()      # 团队空间里「还活着」的源文件
        self.team_content: dict[str, str] = {}  # 团队空间文件内容

    def list_tree(self, key: str, uri: str) -> list[dict]:
        prefix = uri.rstrip("/") + "/"
        entries = []
        for path in sorted(self.team_files | set(self.files)):
            if path.startswith(prefix):
                entries.append({"uri": path, "isDir": False,
                                "modTime": "2026-11-17T00:00:00.000Z"})
        return entries

    def read_content(self, user_id: str, uri: str) -> str:
        if uri in self.team_content:
            return self.team_content[uri]
        if uri in self.files:
            return self.files[uri]
        raise OVError(404, f"File not found: {uri}")

    def user_key(self, member: str) -> str:
        return f"key:{member}"

    def write_text(self, key: str, uri: str, content: str) -> None:
        self.files[uri] = content

    def delete_path(self, key: str, uri: str, recursive: bool = True) -> None:
        if uri not in self.files:
            raise OVError(404, f"File not found: {uri}")
        self.files.pop(uri)
        self.deleted.append(uri)


class FakeSync:
    def __init__(self, members: list[str]) -> None:
        self._members = list(members)

    def members_of(self, team) -> list[str]:
        return list(self._members)

    def sessions_of(self, team) -> list[dict]:
        return []


def _op(uri: str, kind: str, text: str, ts: str, memory_type: str = "experiences",
        rank: int = 1) -> dict:
    return {"team_id": TEAM.team_id, "uri": uri, "kind": kind, "memory_type": memory_type,
            "text": text, "ts": ts, "rank": rank}


class GovernanceTest(unittest.TestCase):
    def setUp(self) -> None:
        pgfixture.reset()
        self.store = MemoryCopyStore()
        self.client = FakeClient()
        self.sync = FakeSync(["alice"])
        self.service = MemoryCopyService(self.client, self.sync, self.store, parallel=1,
                                         per_member_limit=0)

    def tearDown(self) -> None:
        pass

    # ---- 合并 ----

    def test_merge_keeps_newest(self) -> None:
        old = _op(SRC_A, "write", "old", "2026-11-16T10:00:00+00:00")
        new = _op(SRC_A, "write", "new", "2026-11-16T11:00:00+00:00")
        merged = merge_ops([old, new])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["text"], "new")

    def test_merge_same_ts_uses_rank(self) -> None:
        low = _op(SRC_A, "write", "older", "2026-11-16T10:00:00+00:00", rank=1)
        high = _op(SRC_A, "write", "newer", "2026-11-16T10:00:00+00:00", rank=5)
        self.assertEqual(merge_ops([low, high])[0]["text"], "newer")

    def test_delete_wins_over_older_add(self) -> None:
        add = _op(SRC_A, "write", "内容", "2026-11-16T10:00:00+00:00")
        delete = _op(SRC_A, "delete", "", "2026-11-16T11:00:00+00:00")
        merged = merge_ops([add, delete])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["kind"], "delete")

    def test_add_wins_over_older_delete(self) -> None:
        delete = _op(SRC_A, "delete", "", "2026-11-16T10:00:00+00:00")
        add = _op(SRC_A, "write", "重建", "2026-11-16T11:00:00+00:00")
        merged = merge_ops([delete, add])
        self.assertEqual(merged[0]["kind"], "write")

    # ---- 写入与幂等 ----

    def test_write_then_skip_same_content(self) -> None:
        ops = [_op(SRC_A, "write", "内容", "2026-11-16T10:00:00+00:00")]
        first = self.service.apply_ops(TEAM, ops)
        second = self.service.apply_ops(TEAM, ops)
        self.assertEqual(first["copied"], 1)
        self.assertEqual(second["copied"], 0)
        self.assertEqual(second["skipped"], 1)

    def test_older_source_ts_not_written(self) -> None:
        """库里版本更新时，旧内容不能覆盖（跨轮竞态保护）。"""
        newer = _op(SRC_A, "write", "新版", "2026-11-16T12:00:00+00:00")
        self.service.apply_ops(TEAM, [newer])
        before = dict(self.client.files)

        older = _op(SRC_A, "write", "旧版", "2026-11-16T09:00:00+00:00")
        result = self.service.apply_ops(TEAM, [older])
        self.assertEqual(result["copied"], 0)
        self.assertEqual(self.client.files, before)

    # ---- 删除传播 ----

    def test_delete_removes_copy_and_ledger(self) -> None:
        ops = [_op(SRC_A, "write", "内容", "2026-11-16T10:00:00+00:00")]
        self.service.apply_ops(TEAM, ops)
        self.assertEqual(len(self.client.files), 1)

        delete = [_op(SRC_A, "delete", "", "2026-11-16T11:00:00+00:00")]
        result = self.service.apply_ops(TEAM, delete)
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(self.client.files, {})
        self.assertEqual(self.store.rows_of_member(TEAM.team_id, "alice"), [])

    def test_delete_unknown_uri_is_noop(self) -> None:
        delete = [_op(SRC_B, "delete", "", "2026-11-16T11:00:00+00:00")]
        result = self.service.apply_ops(TEAM, delete)
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["skipped"], 1)

    # ---- 墓碑（防振荡）----

    def test_pruned_tombstone_prevents_rewrite(self) -> None:
        ops = [_op(SRC_A, "write", "内容", "2026-11-16T10:00:00+00:00")]
        self.service.apply_ops(TEAM, ops)
        dest = next(iter(self.client.files))
        self.client.delete_path("key:alice", dest)          # 模拟被淘汰删掉
        self.store.mark_pruned(TEAM.team_id, "alice", [SRC_A])

        again = self.service.apply_ops(TEAM, ops)           # 同一版本再次到来
        self.assertEqual(again["copied"], 0)
        self.assertNotIn(dest, self.client.files)           # 不会重新写回来

    def test_changed_content_reactivates_pruned(self) -> None:
        ops = [_op(SRC_A, "write", "内容", "2026-11-16T10:00:00+00:00")]
        self.service.apply_ops(TEAM, ops)
        dest = next(iter(self.client.files))
        self.client.delete_path("key:alice", dest)
        self.store.mark_pruned(TEAM.team_id, "alice", [SRC_A])

        changed = [_op(SRC_A, "write", "内容已更新", "2026-11-16T12:00:00+00:00")]
        result = self.service.apply_ops(TEAM, changed)
        self.assertEqual(result["copied"], 1)
        self.assertIn(dest, self.client.files)

    # ---- 上限淘汰 ----

    def test_prune_keeps_limit(self) -> None:
        service = MemoryCopyService(self.client, self.sync, self.store, parallel=1,
                                    per_member_limit=2, prune_batch=10)
        service.apply_ops(TEAM, [
            _op(SRC_A, "write", "a", "2026-11-16T10:00:00+00:00"),
            _op(SRC_B, "write", "b", "2026-11-16T10:00:01+00:00"),
            _op(SRC_C, "write", "c", "2026-11-16T10:00:02+00:00"),
        ])
        self.assertEqual(service.store.count_active(TEAM.team_id, "alice"), 3)

        result = service.prune(TEAM)
        self.assertEqual(result["pruned"], 1)
        self.assertEqual(service.store.count_active(TEAM.team_id, "alice"), 2)
        self.assertEqual(len(self.client.files), 2)

    def test_prune_exempts_cases(self) -> None:
        service = MemoryCopyService(self.client, self.sync, self.store, parallel=1,
                                    per_member_limit=1, prune_batch=10)
        service.apply_ops(TEAM, [
            _op(SRC_CASE, "write", "案例", "2026-11-16T10:00:00+00:00", memory_type="cases"),
            _op(SRC_A, "write", "经验 a", "2026-11-16T10:00:01+00:00"),
            _op(SRC_B, "write", "经验 b", "2026-11-16T10:00:02+00:00"),
        ])
        service.prune(TEAM)
        rows = service.store.rows_of_member(TEAM.team_id, "alice")
        self.assertIn(SRC_CASE, rows, "cases 应豁免淘汰")
        # 上限只约束可淘汰条目：2 条 experiences 削到 1 条，cases 那条保留（台账留墓碑，故 rows 含 3 行）
        self.assertEqual(service.store.count_active(TEAM.team_id, "alice", exempt=()), 2)
        self.assertEqual(service.store.count_active(TEAM.team_id, "alice"), 1)
        self.assertEqual(len(self.client.files), 2)

    # ---- 成员生命周期 ----

    # ---- 对账：源文件消失 ----

    def test_reconcile_removes_copy_when_source_gone(self) -> None:
        """删掉团队空间其中一条记忆：只有它的成员副本被清，别的照旧。"""
        self.client.team_files = {SRC_A, SRC_B}
        self.service.apply_ops(TEAM, [
            _op(SRC_A, "write", "内容 A", "2026-11-16T10:00:00+00:00"),
            _op(SRC_B, "write", "内容 B", "2026-11-16T10:01:00+00:00"),
        ])
        self.assertEqual(len(self.client.files), 2)

        self.client.team_files.discard(SRC_A)   # 模拟在团队空间手工删掉 A
        result = self.service.reconcile(TEAM)
        self.assertEqual(result["reconciled"], 1)
        self.assertEqual(len(self.client.files), 1)
        self.assertEqual(self.store.rows_of_member(TEAM.team_id, "alice"), [SRC_B])

    def test_reconcile_all_gone_is_skipped(self) -> None:
        """整目录列不出文件时按安全阀跳过（避免一次误判清空所有人副本）。"""
        self.client.team_files = {SRC_A}
        self.service.apply_ops(TEAM, [_op(SRC_A, "write", "内容", "2026-11-16T10:00:00+00:00")])
        self.client.team_files.clear()
        result = self.service.reconcile(TEAM)
        self.assertEqual(result["reconciled"], 0)
        self.assertEqual(len(self.client.files), 1)

    def test_reconcile_keeps_copy_when_source_alive(self) -> None:
        self.client.team_files = {SRC_A}
        self.service.apply_ops(TEAM, [_op(SRC_A, "write", "内容", "2026-11-16T10:00:00+00:00")])
        result = self.service.reconcile(TEAM)
        self.assertEqual(result["reconciled"], 0)
        self.assertEqual(len(self.client.files), 1)

    def test_reconcile_skips_when_listing_empty(self) -> None:
        """团队空间列不出文件时不做破坏性动作。"""
        self.client.team_files = {SRC_A}
        self.service.apply_ops(TEAM, [_op(SRC_A, "write", "内容", "2026-11-16T10:00:00+00:00")])
        self.client.team_files.clear()
        self.service.client.list_tree = lambda key, uri: []
        result = self.service.reconcile(TEAM)
        self.assertEqual(result["reconciled"], 0)
        self.assertEqual(len(self.client.files), 1)

    # ---- 新成员回填 ----

    def test_clean_orphans_removes_only_stale_prefix_files(self) -> None:
        self.client.team_files = {SRC_A}
        self.client.team_content = {SRC_A: "内容 A"}
        self.service.backfill(TEAM)
        good = [u for u in self.client.files if u.endswith("-a.md")]
        self.assertEqual(len(good), 1)

        stale = good[0].replace("experiences/", "cases/")      # 类别错位的残留
        self.client.write_text("key:alice", stale, "旧内容")
        own = "viking://user/alice/memories/experiences/我自己的.md"
        self.client.write_text("key:alice", own, "个人记忆")

        result = self.service.clean_orphans(TEAM)
        self.assertEqual(result["orphans_removed"], 1)
        self.assertNotIn(stale, self.client.files)
        self.assertIn(good[0], self.client.files)             # 正常副本保留
        self.assertIn(own, self.client.files)                 # 自己的记忆保留

    def test_backfill_copies_missing_files(self) -> None:
        self.client.team_files = {SRC_A, SRC_B}
        self.client.team_content = {SRC_A: "内容 A", SRC_B: "内容 B"}
        result = self.service.backfill(TEAM)
        self.assertEqual(result["backfilled"], 2)
        self.assertEqual(len(self.client.files), 2)
        self.assertEqual(sorted(self.store.rows_of_member(TEAM.team_id, "alice")),
                         sorted([SRC_A, SRC_B]))

    def test_backfill_is_idempotent(self) -> None:
        self.client.team_files = {SRC_A}
        self.client.team_content = {SRC_A: "内容 A"}
        self.service.backfill(TEAM)
        again = self.service.backfill(TEAM)
        self.assertEqual(again["backfilled"], 0)

    def test_backfill_only_copies_whitelisted_types(self) -> None:
        traj = "viking://user/TeamRD/memories/trajectories/x.md"
        event = "viking://user/TeamRD/memories/events/2026/11/17/y.md"
        profile = "viking://user/TeamRD/memories/profile.md"
        self.client.team_files = {SRC_A, traj, event, profile}
        self.client.team_content = {SRC_A: "A", traj: "t", event: "e", profile: "p"}
        result = self.service.backfill(TEAM)
        self.assertEqual(result["backfilled"], 1)
        self.assertEqual(self.store.rows_of_member(TEAM.team_id, "alice"), [SRC_A])

    def test_backfill_survives_read_failure(self) -> None:
        self.client.team_files = {SRC_A, SRC_B}
        self.client.team_content = {SRC_A: "内容 A"}      # SRC_B 读不到
        result = self.service.backfill(TEAM)
        self.assertEqual(result["backfilled"], 1)
        self.assertEqual(result["backfill_failed"], 1)

    def test_purge_member_clears_only_team_copies(self) -> None:
        self.service.apply_ops(TEAM, [_op(SRC_A, "write", "内容", "2026-11-16T10:00:00+00:00")])
        own = "viking://user/alice/memories/cases/我自己的.md"
        self.client.write_text("key:alice", own, "个人记忆")

        result = self.service.purge_member(TEAM, "alice")
        self.assertEqual(result["removed_copies"], 1)
        self.assertEqual(list(self.client.files), [own])     # 自己的记忆不动
        self.assertEqual(self.store.rows_of_member(TEAM.team_id, "alice"), [])


if __name__ == "__main__":
    unittest.main()
