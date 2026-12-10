"""项目空间闭环验证：建项目 → 写记忆 → 验三身份 ACL → 从 API 读回 → 清理。

    python scripts/verify_projects_loop.py            # 只读检查现状
    python scripts/verify_projects_loop.py --apply    # 真写记忆并验 ACL
    python scripts/verify_projects_loop.py --cleanup  # 清理本脚本建的测试项目

验收口径（与规则引擎一致）：
    成员可读、局外人 403；项目目录 acl_mode = restricted。
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.collector import (                             # noqa: E402
    _write_with_retry, build_header, content_hash, now_stamp,
)
from src.domain.tenantmem.projects import (                              # noqa: E402
    MEMORY_SUBDIR, delete_project, load_project, project_uri,
)

PROJECT_ID = "verify-proj-loop"
MEMBERS = ("alice", "bob")
OUTSIDER = "Zhi_Liang"
MEMO_NAME = "alice-拜访小美确认排期.md"
MEMO_TEXT = "# 拜访小美确认排期\n\n2026-11-23 拜访安踏小美，确认 AI陪练 12 月上线排期。\n"


def _build_card() -> dict:
    return {
        "project_id": PROJECT_ID, "name": "验证用项目", "status": "active",
        "goal": "验证项目空间：目录、ACL、记忆写入、卡片读写",
        "started_at": "2026-11-24",
        "customers": ["安踏"], "products": ["AI陪练"],
        "members": [{"user": "bob", "level": "read"}], "admin": "alice",
    }


def cmd_apply(client: OVClient, key: str) -> int:
    from src.domain.tenantmem.projects import compile_project, save_project

    project = compile_project(_build_card())
    outcome = save_project(client, key, project)
    if outcome is None or outcome.error:
        print(f"建项目失败：{outcome.error if outcome else '无返回'}")
        return 1
    print(f"项目已建：{project_uri(PROJECT_ID)}  acl_changed={outcome.changed}")

    uri = f"{project_uri(PROJECT_ID, MEMORY_SUBDIR)}/{MEMO_NAME}"
    body = build_header(owner="alice", source="viking://user/alice/memories/events/2026/11/23/x.md",
                        category="events", tenant="安踏", matched_alias="安踏",
                        collected_at=now_stamp(), digest=content_hash(MEMO_TEXT)) + MEMO_TEXT
    _write_with_retry(client, key, uri, body)
    print(f"记忆已写入：{uri}")

    time.sleep(3)
    print("\n--- 三个身份读同一条记忆 ---")
    failures = 0
    for user in MEMBERS:
        try:
            text = client.read_uri(client.user_key(user), uri)
            print(f"  {user:10} 可读 {len(text)} 字  ✓")
        except OVError as exc:
            print(f"  {user:10} 拒绝 {exc.status}  ✗（应为可读）")
            failures += 1
    try:
        client.read_uri(client.user_key(OUTSIDER), uri)
        print(f"  {OUTSIDER:10} 可读  ✗（泄漏！应拒绝）")
        failures += 1
    except OVError as exc:
        print(f"  {OUTSIDER:10} 拒绝 {exc.status}  ✓")

    acl = client.get_acl(key, project_uri(PROJECT_ID))
    mode = acl.get("acl_mode")
    effective = [(e.get("principal"), e.get("level")) for e in acl.get("effective_entries") or []]
    print(f"\nACL: mode={mode} effective={effective}")
    if mode != "restricted":
        print("  ✗ 目录未收紧，局外人可能通过继承读到")
        failures += 1

    card = load_project(client, key, PROJECT_ID)
    print(f"项目卡读回：{card.name if card else '(空)'}  customers={card.customers if card else ()}")
    if card is None:
        failures += 1

    print(f"\n{'全部通过' if not failures else f'{failures} 项未通过'}")
    return 0 if not failures else 1


def cmd_cleanup(client: OVClient, key: str) -> int:
    if load_project(client, key, PROJECT_ID) is None:
        print("没有残留的测试项目")
        return 0
    delete_project(client, key, PROJECT_ID)
    time.sleep(2)
    print("已删除测试项目" if load_project(client, key, PROJECT_ID) is None else "删除后仍存在")
    return 0


def cmd_status(client: OVClient, key: str) -> int:
    card = load_project(client, key, PROJECT_ID)
    if card is None:
        print("测试项目不存在（先跑 --apply）")
        return 0
    print(f"存在：{card.name}  status={card.status}  goal={card.goal[:40]}")
    try:
        nodes = client.list_tree(key, project_uri(PROJECT_ID, MEMORY_SUBDIR))
        print(f"记忆数：{sum(1 for n in nodes if isinstance(n, dict) and not n.get('isDir'))}")
    except OVError as exc:
        print(f"读记忆目录失败：{exc.status}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="真写项目与记忆并验 ACL")
    parser.add_argument("--cleanup", action="store_true", help="删除测试项目")
    parser.add_argument("--status", action="store_true", help="只看现状")
    args = parser.parse_args()

    client = OVClient(load_config())
    key, _ = client.admin_key()

    if args.cleanup:
        return cmd_cleanup(client, key)
    if args.apply:
        return cmd_apply(client, key)
    return cmd_status(client, key)


if __name__ == "__main__":
    raise SystemExit(main())
