"""验证：规则内嵌权限（项目级 ACL）能否形成「小明写 → 小王读」的真隔离闭环。

场景映射（本地 demo 账号的真实用户）：
    alice      = 小明（项目A 负责人，admin，能写能管）
    bob        = 小王（项目A 成员，只读）
    Zhi_Liang  = 局外人（不该看到任何东西）

验证的是「规则模板里 access 段」这一个动作在两件事上的效果：
    1. 直读（content/read）—— 小王能读，局外人被拒
    2. 检索（search）—— 这是小王「第二天复习」的真实路径，最容易泄漏

    python scripts/verify_project_acl_loop.py
    python scripts/verify_project_acl_loop.py --cleanup
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config   # noqa: E402

PROBE_ROOT = "viking://resources/tenants/_aclprobe"
PROJECT = f"{PROBE_ROOT}/projects/项目A"
FILE = f"{PROJECT}/an-拜访小美-20261123.md"

BODY = """# 安踏项目A · 拜访记录

2026-11-23 与安踏方小美沟通上线节奏，确认 12 月中旬前完成库存同步联调，
接口人约定下周一给测试环境账号。
"""


def _read(client: OVClient, key: str, uri: str) -> str:
    """读正文；被 ACL 拒绝时返回空串（不抛异常，方便表格化对比）。"""
    try:
        return client.read_uri(key, uri)
    except OVError:
        return ""


def _search(client: OVClient, key: str, query: str, target: str) -> int:
    """检索命中数；被拒绝时返回 -1。"""
    try:
        result = client.search(key, query, target_uri=target, limit=10)
        return len(result.get("hits") or [])
    except OVError:
        return -1


def _row(label: str, value: str) -> None:
    print(f"   {label:<22} {value}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup", action="store_true", help="只清理验证产物")
    args = parser.parse_args()

    cfg = load_config()
    client = OVClient(cfg)
    alice = client.user_key("alice")
    bob = client.user_key("bob")
    outsider = client.user_key("Zhi_Liang")

    if args.cleanup:
        client.mkdir(alice, PROBE_ROOT)
        try:
            client.set_acl(alice, PROBE_ROOT, [], acl_mode="inherit")
        except OVError:
            pass
        client.delete_path(alice, PROBE_ROOT, recursive=True)
        print("已清理", PROBE_ROOT)
        return 0

    print("== 1. 账号 ACL 开关（关掉的话下面全是摆设）==")
    _row("acl_enabled", str(client.acl_enabled()))

    print("\n== 2. 小明写入项目A记忆 ==")
    client.mkdir(alice, PROJECT)
    client.write_text(alice, FILE, BODY)
    _row("写入", FILE)
    time.sleep(4)

    print("\n== 3. 规则里的 access 段：restricted + bob 只读 ==")
    client.ensure_acl_target(alice, PROJECT)
    client.set_acl(alice, PROJECT, [
        {"principal": "user:bob", "level": "read"},
        {"principal": "user:alice", "level": "manage"},
    ], acl_mode="restricted")
    report = client.get_acl(alice, PROJECT)
    _row("acl_mode", str(report.get("acl_mode")))
    _row("direct", str(report.get("direct_entries")))
    _row("inherited", str(report.get("inherited_entries")))
    _row("effective", str(report.get("effective_entries")))

    print("\n== 4. 直读隔离 ==")
    for label, key in (("alice(管理)", alice), ("bob(有权限)", bob),
                       ("Zhi_Liang(局外人)", outsider)):
        text = _read(client, key, FILE)
        _row(label, f"OK {len(text)} 字" if text else "拒绝/空")

    print("\n== 5. 检索隔离（未重建索引时）==")
    for label, key in (("alice(管理)", alice), ("bob(有权限)", bob),
                       ("Zhi_Liang(局外人)", outsider)):
        _row(label, f"命中 {_search(client, key, '安踏 小美 拜访', PROJECT)} 条")

    print("\n== 6. 重建索引后（ACL 变更必须扩散到检索层）==")
    try:
        client.reindex(alice, PROJECT)
        time.sleep(5)
    except OVError as exc:
        _row("reindex", f"失败 {exc.message[:60]}")
    for label, key in (("alice(管理)", alice), ("bob(有权限)", bob),
                       ("Zhi_Liang(局外人)", outsider)):
        _row(label, f"命中 {_search(client, key, '安踏 小美 拜访', PROJECT)} 条")

    print("\n完成。清理用：python scripts/verify_project_acl_loop.py --cleanup")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
