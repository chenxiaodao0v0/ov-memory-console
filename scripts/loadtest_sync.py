"""本地并发压测：造一个临时团队，把团队会话并发回流到 N 个成员，量吞吐与幂等。

用法：
    $env:OV_ROOT_KEY = "<root key>"
    python scripts/loadtest_sync.py --members bob,Baogen_Zhang --concurrency 8

做的事：
  1. 建临时团队 `loadtest-<ts>`（memory_user 取研发团队那把，成员指定）；
  2. 直接调控制台 `POST /api/team/sync` 触发一轮，等它跑完；
  3. 打印耗时、每状态计数、目标会话数与水位；
  4. 再跑一轮验证幂等（应全部 current）；
  5. `--keep` 保留现场，否则删除临时团队与目标会话（动作产物保留）。

不会改动真实团队成员，也不动 `rd-team`。
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from src.core import db  # noqa: E402
from src.core.ovclient import OVClient, load_config  # noqa: E402

CONSOLE = "http://127.0.0.1:8765"


def console(path: str, body: dict | None = None) -> dict:
    cfg = load_config()
    headers = {"Content-Type": "application/json"}
    if cfg.console_token:
        headers["X-Console-Token"] = cfg.console_token
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(CONSOLE + path, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def wait_round(label: str) -> tuple[dict, float]:
    began = time.time()
    while True:
        time.sleep(5)
        state = console("/api/team/sync")
        if not state.get("running"):
            return state, round(time.time() - began, 1)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--members", default="bob,Baogen_Zhang")
    parser.add_argument("--concurrency", type=int, default=0, help="只做展示，改配置里的值")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    members = [m.strip() for m in args.members.split(",") if m.strip()]

    cfg = load_config()
    client = OVClient(cfg)
    team_id = f"loadtest-{int(time.time())}"
    memory_user = "TeamRD"

    db.configure(cfg.db_url)
    with db.connect() as con:
        con.execute("INSERT INTO teams (team_id,name,slug,owner_user_id,group_id,created_at,memory_user,gateway_key_id)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (team_id, "并发压测", "loadtest", "alice", f"tm-{team_id}", cfg.server_url, memory_user, ""))
        for user in members:
            con.execute("INSERT INTO team_members (team_id,user_id,role,added_at) VALUES (?,?,?,?)",
                        (team_id, user, "member", time.strftime("%Y-%m-%dT%H:%M:%S+00:00")))
    print(f"临时团队 {team_id}，成员 {members}，并发 {cfg.team_sync_concurrency}")

    try:
        started = console("/api/team/sync", {"action": "run", "team_id": team_id})
        print("触发:", started)
        state, elapsed = wait_round("首轮")
        report = state.get("last_report") or {}
        print(f"首轮耗时 {elapsed}s，计数 {report.get('counts')}，队列 {state.get('queue')}")
        if report.get("errors"):
            print("错误:", report["errors"][:3])

        console("/api/team/sync", {"action": "run", "team_id": team_id})
        state, elapsed = wait_round("幂等轮")
        print(f"幂等轮耗时 {elapsed}s，计数 {(state.get('last_report') or {}).get('counts')}"
              "（应全部 current）")

        for user in members:
            key = client.user_key(user)
            resp = client._request("GET", "/api/v1/sessions", key, params={"limit": 200})
            items = resp.get("sessions") if isinstance(resp, dict) else resp
            sids = [s.get("session_id") for s in (items or [])
                    if str(s.get("session_id", "")).startswith("team-sync-")]
            print(f"  {user:15} 回流会话 {len(sids)} 个")
    finally:
        if not args.keep:
            with db.connect() as read_conn:
                rows = read_conn.execute(
                    "SELECT personal_user, session_id FROM team_sync WHERE team_id=?", (team_id,)).fetchall()
            for user, sid in rows:
                target = f"team-sync-loadtest-{sid[-10:]}-{user.lower().replace('_', '-')}"
                try:
                    client.delete_path(client.user_key(user),
                                       f"viking://user/{user}/sessions/{target}")
                except Exception:
                    pass
            with db.connect() as con:
                con.execute("DELETE FROM team_sync WHERE team_id=?", (team_id,))
                con.execute("DELETE FROM team_members WHERE team_id=?", (team_id,))
                con.execute("DELETE FROM teams WHERE team_id=?", (team_id,))
            print("已清理临时团队与目标会话（派生产物保留）")


if __name__ == "__main__":
    main()
