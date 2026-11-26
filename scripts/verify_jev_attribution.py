"""端到端验证：真实记忆 → Jev 判定 → 写入项目目录 → 三身份验 ACL。

    python scripts/verify_jev_attribution.py --dry-run        # 只判定，不写
    python scripts/verify_jev_attribution.py --apply          # 真写并验权限
    python scripts/verify_jev_attribution.py --cleanup        # 清理测试项目

前置：Jev sidecar 已在跑（默认 http://127.0.0.1:8788），
      可用 JEV_BASE_URL / JEV_API_KEY 覆盖。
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
from src.domain.tenantmem.features import build_feature                  # noqa: E402
from src.domain.tenantmem.projects import (                              # noqa: E402
    MEMORY_SUBDIR, compile_project, delete_project, load_project,
    project_uri, save_project,
)
from src.domain.tenantmem.semantic import (                              # noqa: E402
    HttpJevProvider, ProjectOption, decide, format_verdict,
)

OUTSIDER = "Zhi_Liang"
MEMBERS = ("alice", "bob")

# 两个测试项目：一个安踏陪练，一个福耀库存
TEST_PROJECTS = [
    {"project_id": "jev-anta-01", "name": "安踏AI陪练一期", "aliases": ["ANTA"],
     "goal": "12月前完成陪练功能上线，覆盖销售话术训练，涉及评分算法与话术库",
     "customers": ["安踏"], "products": ["AI陪练"]},
    {"project_id": "jev-fuyao-01", "name": "福耀库存同步联调", "aliases": ["Fuyao"],
     "goal": "完成库存字段映射与增量同步联调，解决门店库存对账差异",
     "customers": ["福耀"], "products": ["库存同步"]},
]

# 真实池子里挑的样本：前两条应命中项目，后两条应不命中
SAMPLES = [
    ("安踏陪练（应 jev-anta-01）", "weng xiaomei"),
    ("福耀库存（应 jev-fuyao-01）", "fuyao"),
]

# 演示样本：池子里还没有「安踏/福耀项目」的真实记忆（项目本身是新的），
# 所以用一组贴近真实业务的记忆走完整写入 + ACL 链路，验证机制本身。
DEMO_MEMORIES = [
    ("安踏陪练", {"title": "拜访小美确认排期",
                  "summary": "2026-11-23 拜访安踏（ANTA）小美，确认 AI陪练 12 月上线排期，"
                             "涉及销售话术训练场景", "category": "events"}),
    ("福耀库存", {"title": "福耀（Fuyao）库存字段映射联调",
                  "summary": "完成福耀库存同步的字段映射与增量同步联调，解决门店库存对账差异",
                  "category": "cases"}),
    ("星巴克课程", {"title": "星巴克（Starbucks）课程学习数据修复",
                    "summary": "修复星巴克课程学习数据重复计数问题，调整派生字段口径",
                    "category": "cases"}),
    ("PG 调优", {"title": "PostgreSQL 连接池调优",
                 "summary": "调整数据库连接池大小与超时参数，解决高峰期连接等待",
                 "category": "experiences"}),
]


def _sample_memories(client: OVClient, limit: int = 40) -> list[dict]:
    """从 alice 的真实记忆里取样本，覆盖「安踏」「福耀」两类。"""
    out: list[dict] = []
    seen_titles: set[str] = set()
    for entry in client.list_memories("alice")[:800]:
        try:
            body = client.read_content("alice", entry["uri"])
        except OVError:
            continue
        feature = build_feature(entry, body)
        if not feature.title or feature.title in seen_titles:
            continue
        text = f"{feature.title}\n{feature.summary}\n{feature.text}".lower()
        if ("安踏" in text or "anta" in text or "陪练" in text
                or "福耀" in text or "fuyao" in text):
            seen_titles.add(feature.title)
            out.append({"feature": feature, "body": body})
        if len(out) >= limit:
            break
    return out


def cmd(apply: bool, cleanup: bool, limit: int, demo: bool) -> int:
    client = OVClient(load_config())
    key, _ = client.admin_key()

    if cleanup:
        for spec in TEST_PROJECTS:
            pid = spec["project_id"]
            if load_project(client, key, pid) is not None:
                delete_project(client, key, pid)
                print(f"已删除测试项目 {pid}")
        return 0

    provider = HttpJevProvider(
        base_url=os.environ.get("JEV_BASE_URL", "http://127.0.0.1:8788"),
        api_key=os.environ.get("JEV_API_KEY", ""),
        timeout=float(os.environ.get("JEV_TIMEOUT", "60")))

    try:
        provider.health()
    except Exception as exc:                                  # noqa: BLE001
        print(f"Jev 不可用：{exc}\n先启动 sidecar 再跑。")
        return 2

    options = [ProjectOption(p["project_id"], p["name"], p["goal"],
                              tuple(p.get("customers") or ()),
                              tuple(p.get("products") or ()))
               for p in TEST_PROJECTS]

    if apply:
        for spec in TEST_PROJECTS:
            record = dict(spec)
            record.update({"status": "active", "started_at": "2026-11-25",
                           "members": [{"user": "bob", "level": "read"}], "admin": "alice"})
            outcome = save_project(client, key, compile_project(record))
            state = "已就绪" if outcome and not outcome.error else f"失败 {outcome.error}"
            print(f"项目 {spec['project_id']}: {state}")

    print(f"\n=== 采样{'（演示样本）' if demo else '真实记忆'}并判定 ===")
    if demo:
        samples = [{"feature": _demo_feature(name, raw), "body": raw["summary"]}
                   for name, raw in DEMO_MEMORIES]
    else:
        samples = _sample_memories(client, limit)
    print(f"共 {len(samples)} 条\n")

    stats = {"auto": 0, "review": 0, "inbox": 0}
    written = 0
    for item in samples:
        feature = item["feature"]
        verdict = decide(feature.match_input(), options, provider)
        stats[verdict.decision] += 1
        print(f"  {format_verdict(verdict):44s} {feature.title[:40]}")

        if not apply or not verdict.landed:
            continue
        uri = f"{project_uri(verdict.project_id, MEMORY_SUBDIR)}/alice-{_slug(feature.title)}.md"
        header = build_header(
            owner="alice", source=feature.uri, category=feature.category,
            tenant="", matched_alias=verdict.project_id,
            collected_at=now_stamp(), digest=content_hash(item["body"]),
            matched_in=f"jev:{verdict.probability:.2f}")
        try:
            _write_with_retry(client, key, uri,
                              header + f"# {feature.title}\n\n{item['body'][:2000]}\n")
            written += 1
        except OVError as exc:
            print(f"    写入失败：{exc.status} {exc.message}")

    print(f"\n分流：auto={stats['auto']} review={stats['review']} inbox={stats['inbox']}")
    if apply:
        print(f"已写入 {written} 条")
        _verify_acl(client, key)
    return 0


def _slug(title: str) -> str:
    keep = "".join(ch for ch in title if ch.isalnum() or ch in "-_ ")
    return (keep.strip().replace(" ", "-") or "untitled")[:50]


def _demo_feature(name: str, raw: dict) -> Any:
    """演示样本没有真实 URI，构一个内存版特征即可（判定只用到内容字段）。"""
    from src.domain.tenantmem.features import build_feature

    return build_feature({"uri": f"demo://{name}.md",
                          "user_id": "alice",
                          "category": raw.get("category", "")},
                         f"# {raw['title']}\n\n{raw['summary']}\n")


def _verify_acl(client: OVClient, key: str) -> None:
    """三个身份读同一条记忆：成员可读，局外人 403。"""
    print("\n=== 权限验证 ===")
    for spec in TEST_PROJECTS:
        pid = spec["project_id"]
        folder = project_uri(pid, MEMORY_SUBDIR)
        try:
            nodes = client.list_tree(key, folder)
        except OVError as exc:
            print(f"  {pid}: 读目录失败 {exc.status}")
            continue
        files = [n for n in nodes
                 if isinstance(n, dict) and not n.get("isDir")
                 and str(n.get("rel_path") or n.get("name") or "").endswith(".md")]
        if not files:
            print(f"  {pid}: 没有记忆，跳过")
            continue
        name = str(files[0].get("rel_path") or files[0].get("name")).strip("/")
        uri = f"{folder}/{name}"
        acl = client.get_acl(key, project_uri(pid))
        print(f"  {pid}  acl_mode={acl.get('acl_mode')}  "
              f"effective={[(e.get('principal'), e.get('level')) for e in acl.get('effective_entries') or []]}")
        for user in (*MEMBERS, OUTSIDER):
            try:
                text = client.read_uri(client.user_key(user), uri)
                mark = "✗ 泄漏" if user == OUTSIDER else "✓"
                print(f"    {user:11} 可读 {len(text)} 字 {mark}")
            except OVError as exc:
                mark = "✓" if user == OUTSIDER else "✗ 应可读"
                print(f"    {user:11} 拒绝 {exc.status} {mark}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="真写项目与记忆并验 ACL")
    parser.add_argument("--cleanup", action="store_true", help="删除测试项目")
    parser.add_argument("--limit", type=int, default=12, help="采样条数上限")
    parser.add_argument("--demo", action="store_true", help="用演示样本走完整链路")
    args = parser.parse_args()
    return cmd(args.apply, args.cleanup, args.limit, args.demo)


if __name__ == "__main__":
    raise SystemExit(main())
