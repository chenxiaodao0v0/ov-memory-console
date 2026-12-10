"""本地真机验证：租户记忆归集

先 dry-run 看结果，再 --apply 真正写入，最后验证读回与幂等。

    python scripts/verify_tenant_collect.py            # 只看
    python scripts/verify_tenant_collect.py --apply    # 真写
    python scripts/verify_tenant_collect.py --cleanup  # 清理验证产物
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config    # noqa: E402
from src.domain.tenantmem.collector import (                     # noqa: E402
    COLLECT_ROOT, TENANT_FILE, MEMORY_SUBDIR, collect_user, tenant_uri,
)
from src.domain.tenantmem.rules import compile_tenants           # noqa: E402

def load_tenants(config_path: str = "") -> dict:
    """读 config.json 的 tenant_tenants；读不到就用内置兜底。

    白名单是配置不是代码——脚本和控制台必须读同一份，
    否则会出现「控制台能归集的脚本识别不出来」这种对不上的情况。
    """
    path = config_path or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")
    try:
        raw = json.load(open(path, encoding="utf-8"))
        configured = raw.get("tenant_tenants") or {}
        if configured:
            return {str(k): [str(a) for a in (v or [])] for k, v in configured.items()}
    except Exception:                                        # noqa: BLE001
        pass
    return dict(DEFAULT_TENANTS)

DEFAULT_TENANTS = {
    "星巴克": ["starbucks", "sbux"],
    "乐高": ["lego"],
    "福耀": ["fuyao"],
    "喜茶": ["heytea"],
    "波司登": ["bsd"],
    "快乐蜂": ["jfcchina"],
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", default="alice")
    parser.add_argument("--limit", type=int, default=0, help="0=全部")
    parser.add_argument("--apply", action="store_true", help="真正写入")
    parser.add_argument("--cleanup", action="store_true", help="删除本次验证产物")
    parser.add_argument("--config", default="", help="config.json 路径")
    args = parser.parse_args()

    client = OVClient(load_config())
    admin_key, _ = client.admin_key()
    tenants = load_tenants(args.config)
    index = compile_tenants(tenants)
    stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    if args.cleanup:
        for tenant in tenants:
            uri = tenant_uri(tenant)
            try:
                client.delete_path(admin_key, uri, recursive=True)
                print(f"  已删除 {uri}")
            except OVError as exc:
                print(f"  跳过 {uri}: {exc}")
        return 0

    print("=" * 56)
    print(f" 租户记忆归集 · {args.user} · {'写入' if args.apply else 'dry-run'}")
    print("=" * 56)

    stats = collect_user(client, admin_key, args.user, index,
                         limit=args.limit, dry_run=not args.apply,
                         collected_at=stamp)
    print(f"  扫描 {stats.scanned}  命中 {stats.matched}  "
          f"复制 {stats.copied}  跳过 {stats.skipped}  "
          f"敏感 {stats.indexed}  失败 {stats.failed}  疑似 {stats.suspect}")
    for result in stats.results[:12]:
        print(f"    [{result.tenant}] {result.action:<8} {result.target.split('/')[-1][:40]}")

    if not args.apply:
        print("\n（未写入。加 --apply 真正执行）")
        return 0

    print()
    print("-" * 56)
    print(" 写入后核对")
    print("-" * 56)
    for tenant in tenants:
        uri = tenant_uri(tenant, TENANT_FILE)
        try:
            text = client.read_uri(admin_key, uri)
        except OVError:
            continue
        print(f"\n  {tenant}: {len(text)} 字节")
        print("  " + "\n  ".join(text.splitlines()[:14]))

    print()
    print("-" * 56)
    print(" 幂等验证：再跑一次")
    print("-" * 56)
    again = collect_user(client, admin_key, args.user, index,
                         limit=args.limit, dry_run=False, collected_at=stamp)
    print(f"  复制 {again.copied}  跳过 {again.skipped}  "
          f"（期望复制 0、跳过 = 上次复制数）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
