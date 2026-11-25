"""团队回流的会话选取：时间戳必须取「会话详情」，不能信列表里的 mod_time。

背景：OV 的 `GET /api/v1/sessions` 对每个会话都返回「当前时刻」作为 mod_time，
连三周前的老会话也一样（2026-11-25 实测）。旧实现拿它做空闲判断，结果恒为
「刚活跃过」→ 每轮都 sessions=0，团队记忆永远不会回流。
"""

from __future__ import annotations

import os
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.teamsync import SKIP_SESSION_PREFIXES, TeamSyncService  # noqa: E402


class _Team:
    memory_user = "team-fake"


FAKE_TEAM = _Team()


class FakeClient:
    """按会话 id 返回详情；detail 里给真实的 updated_at。"""

    def __init__(self, detail_by_id: dict[str, dict], list_items: list[dict]) -> None:
        self.detail_by_id = detail_by_id
        self.list_items = list_items
        self.detail_calls: list[str] = []

    def user_key(self, user: str) -> str:
        return "fake-key"

    def _request(self, method, path, key, *, params=None, body=None):
        if path == "/api/v1/sessions":
            return self.list_items
        sid = path.rsplit("/", 1)[-1]
        self.detail_calls.append(sid)
        return self.detail_by_id.get(sid, {})


def _iso(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) - delta).isoformat().replace("+00:00", "Z")


class SessionsOfTests(unittest.TestCase):
    def make_service(self, client, min_idle_seconds: int = 1800) -> TeamSyncService:
        service = TeamSyncService.__new__(TeamSyncService)  # 跳过 __init__ 的依赖装配
        service.client = client
        service.max_sessions = 30
        service.min_idle_seconds = min_idle_seconds
        return service

    def test_list_mod_time_being_now_does_not_hide_old_sessions(self) -> None:
        # 列表里所有 mod_time 都是"现在"（真实 OV 的行为），但详情显示三周前
        now_text = _iso(timedelta(0))
        old = _iso(timedelta(days=21))
        client = FakeClient(
            detail_by_id={"sid-old": {"updated_at": old}},
            list_items=[{"session_id": "sid-old", "mod_time": now_text}],
        )
        picked = self.make_service(client).sessions_of(FAKE_TEAM)
        self.assertEqual([item["session_id"] for item in picked], ["sid-old"],
                         "老会话必须被选中，不能被列表里的假 mod_time 挡掉")

    def test_recently_active_session_is_skipped(self) -> None:
        recent = _iso(timedelta(minutes=3))
        client = FakeClient(
            detail_by_id={"sid-new": {"updated_at": recent}},
            list_items=[{"session_id": "sid-new", "mod_time": recent}],
        )
        self.assertEqual(self.make_service(client).sessions_of(FAKE_TEAM), [],
                         "三分钟前还在聊的会话不该被搬走")

    def test_internal_sessions_are_skipped_without_detail_lookup(self) -> None:
        sid = f"{SKIP_SESSION_PREFIXES[0]}whatever"
        client = FakeClient(
            detail_by_id={sid: {"updated_at": _iso(timedelta(days=1))}},
            list_items=[{"session_id": sid, "mod_time": _iso(timedelta(0))}],
        )
        self.assertEqual(self.make_service(client).sessions_of(FAKE_TEAM), [])
        self.assertEqual(client.detail_calls, [], "内部会话不必再查详情")

    def test_detail_failure_falls_back_to_treating_as_idle(self) -> None:
        client = FakeClient(
            detail_by_id={},  # 详情查不到 -> updated_at 为空
            list_items=[{"session_id": "sid-unknown", "mod_time": _iso(timedelta(0))}],
        )
        picked = self.make_service(client).sessions_of(FAKE_TEAM)
        self.assertEqual([item["session_id"] for item in picked], ["sid-unknown"],
                         "拿不到时间就当它不活跃，保持与旧行为一致")

    def test_zero_idle_picks_everything(self) -> None:
        recent = _iso(timedelta(seconds=5))
        client = FakeClient(
            detail_by_id={"sid": {"updated_at": recent}},
            list_items=[{"session_id": "sid", "mod_time": recent}],
        )
        self.assertEqual(len(self.make_service(client, min_idle_seconds=0).sessions_of(FAKE_TEAM)), 1)


if __name__ == "__main__":
    unittest.main()
