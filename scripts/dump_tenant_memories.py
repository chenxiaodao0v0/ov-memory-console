"""把命中租户的记忆逐条读出来（标题+摘要），供人工归纳项目卡片。

用 rules.match_alias（ASCII 带词边界），避免 `ps` 命中 `snapshot` 这类误判。
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402
from src.domain.tenantmem.rules import match_alias                       # noqa: E402
from src.paths import ROOT                                               # noqa: E402

TARGETS = {}


def load_tenants() -> dict[str, list[str]]:
    try:
        raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        table = raw.get("tenant_tenants") or {}
    except Exception:                                        # noqa: BLE001
        table = {}
    return {str(k): [str(a) for a in (v or []) if str(a).strip()]
            for k, v in table.items() if str(k).strip()}


def hit_tenant(text: str, tenants: dict[str, list[str]]) -> str:
    for name, ids in tenants.items():
        if name in text:
            return name
        for tenant_id in ids:
            if match_alias(text, tenant_id):
                return name
    return ""


def main() -> int:
    client = OVClient(load_config())
    tenants = load_tenants()
    groups: dict[str, list[dict]] = {}
    users = [str(u.get("user_id") or "") for u in client.users() if u.get("user_id")]
    seen: set[str] = set()

    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if not uri or uri in seen:
                continue
            seen.add(uri)
            title = str(entry.get("title") or entry.get("name") or "")
            raw_name = uri.rsplit("/", 1)[-1]
            tenant = hit_tenant(f"{title} {raw_name}", tenants)
            if not tenant:
                continue
            try:
                body = client.read_content(user, uri)
            except OVError:
                continue
            feature = build_feature(entry, body)
            groups.setdefault(tenant, []).append({
                "user": user, "uri": uri, "title": feature.title,
                "category": feature.category, "date": feature.date,
                "summary": (feature.summary or "")[:220],
            })

    for tenant, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        print(f"\n{'=' * 78}")
        print(f"【{tenant}】{len(items)} 条")
        print("=" * 78)
        for item in items:
            print(f"\n  · {item['title'][:70]}")
            print(f"    [{item['category']}] {item['date'] or '—'}  {item['uri'].split('/memories/')[-1][:60]}")
            if item["summary"]:
                print(f"    {item['summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
