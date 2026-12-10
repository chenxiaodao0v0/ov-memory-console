"""验证：规则引擎 → 项目空间 → ACL 的完整闭环。

用真实个人记忆做池子（规则匹配「星巴克」），写到真实租户下的验证子目录，
再用真实用户身份检查「成员可读、局外人读不到」。

    python scripts/verify_rule_engine_loop.py            # dry-run，只看命中
    python scripts/verify_rule_engine_loop.py --apply    # 真写 + 设 ACL
    python scripts/verify_rule_engine_loop.py --cleanup  # 清理产物
"""

from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config        # noqa: E402
from src.domain.tenantmem.collector import tenant_uri              # noqa: E402
from src.domain.tenantmem.rule_service import run_rules            # noqa: E402
from src.domain.tenantmem.rules_engine import compile_rules        # noqa: E402
from src.domain.tenantmem.spaces import acl_snapshot              # noqa: E402

# 用真实租户名，但产物落在独立的验证子目录，验证完整目录删掉
PROBE_OUTPUT = "projects/_aclprobe"

RULE = {
    "id": "starbucks-probe",
    "name": "星巴克验证",
    "enabled": True,
    "scope": {"users": ["alice"], "since_days": 365, "limit": 20},
    "tenants": ["星巴克"],
    "members": {"bob": "read", "alice": "write"},
    "admin": "alice",
    "summary_only": False,
    "output": PROBE_OUTPUT,
    "match": {
        "any_of": [
            {"title_contains": ["星巴克", "starbucks", "sbux"]},
            {"text_contains": ["星巴克", "starbucks"]},
        ]
    },
}


def _row(label: str, value: str) -> None:
    print(f"   {label:<20} {value}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--cleanup", action="store_true")
    args = parser.parse_args()

    client = OVClient(load_config())
    space = tenant_uri("星巴克", PROBE_OUTPUT)
    key, _ = client.admin_key()

    if args.cleanup:
        try:
            client.delete_path(key, space, recursive=True)
            print("已清理", space)
        except OVError as exc:
            print("清理失败：", exc)
        return 0

    rule = compile_rules([RULE])[0]
    print(f"== 规则 {rule.id}：{rule.name} ==")
    _row("产物目录", space)
    _row("成员", str(rule.members) + " admin=" + rule.admin)
    _row("账号 ACL", str(client.acl_enabled()))

    dry = run_rules(client, [rule], store=None, dry_run=True)
    stats = dry["rules"][0]["stats"]
    print("\n== dry-run 命中 ==")
    _row("扫描", str(stats["scanned"]))
    _row("读正文候选", str(stats["candidates"]))
    _row("命中", str(stats["matched"]))
    for sample in stats["samples"][:5]:
        _row("  -", f"{sample['user_id']} | {sample['title'][:36]}")

    if not args.apply:
        print("\n加 --apply 真写并设 ACL")
        return 0

    print("\n== 真实执行 ==")
    applied = run_rules(client, [rule], store=None, dry_run=False)
    out = applied["rules"][0]
    _row("写入", str(out["stats"]["copied"]))
    _row("ACL", str(out["acl"]))
    time.sleep(3)

    print("\n== 目标目录 ACL 快照 ==")
    snap = acl_snapshot(client, key, [space])
    for row in snap["rows"]:
        _row("acl_mode", str(row.get("acl_mode")))
        _row("direct", str(row.get("direct")))
        _row("effective", str(row.get("effective")))

    # 找一个刚写进去的文件做直读验证
    nodes = client.list_tree(key, f"{space}/memory")
    files = [f"{space}/memory/{n.get('rel_path') or n.get('name')}"
             for n in nodes if isinstance(n, dict) and not n.get("isDir")]
    print(f"\n== 直读验证（共 {len(files)} 个文件）==")
    if not files:
        _row("结果", "没有文件，无法验证")
        return 1
    probe = files[0]
    _row("探针文件", probe.rsplit("/", 1)[-1])
    for label, uid in (("alice(写)", "alice"), ("bob(读)", "bob"),
                       ("Zhi_Liang(局外人)", "Zhi_Liang")):
        try:
            text = client.read_uri(client.user_key(uid), probe)
            _row(label, f"OK {len(text)} 字")
        except OVError as exc:
            _row(label, f"拒绝 {exc.status}")

    print("\n== 检索隔离（bob 应命中，局外人 0）==")
    for label, uid in (("bob", "bob"), ("Zhi_Liang", "Zhi_Liang")):
        try:
            hits = client.search(client.user_key(uid), "星巴克 会员 积分",
                                 target_uri=space, limit=10)
            _row(label, f"{len(hits.get('hits') or [])} 条")
        except OVError as exc:
            _row(label, f"拒绝 {exc.status}")

    print("\n清理：python scripts/verify_rule_engine_loop.py --cleanup")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
