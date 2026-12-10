"""全量对照实验：确定性关键词匹配 vs Jev 语义判定。

**实验任务**：一条记忆属于哪个客户（租户）。

**真值口径（只用中文客户名）**
别名表里有 `ps`（宝胜）、`cdn`（西顿）这种 2~3 位短码，拿它们当真值会自己骗自己
—— `snapshot` 里就含 `ps`。所以真值只看中文客户名是否出现在标题/正文；
短码只参与「关键词法」的对照，用来暴露它自己的误判。

**三组样本**
    P 标题出现客户名     → 真值：属于该客户
    W 仅正文出现客户名   → 真值：大概率只是顺带提及，不算归属
    N 标题正文都不出现   → 真值：不属于任何客户

**两种方法**
    关键词法（生产现状）：标题或正文出现任一别名就判命中
    Jev：Choice 选客户，取选中项概率，按阈值判归属
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402
from src.domain.tenantmem.semantic import HttpJevProvider, JevError      # noqa: E402
from src.paths import ROOT                                               # noqa: E402

NONE_LABEL = "none"
NONE_DESC = "不属于以上任何客户：通用技术内容、内部工具，或与客户无关的工作"
THRESHOLDS = (0.90, 0.80, 0.70)


def load_tenants() -> dict[str, list[str]]:
    try:
        raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        table = raw.get("tenant_tenants") or {}
    except Exception:                                        # noqa: BLE001
        table = {}
    return {str(k): [str(a) for a in (v or []) if str(a).strip()]
            for k, v in table.items() if str(k).strip()}


def alias_hits(text: str, aliases: list[str]) -> bool:
    low = (text or "").lower()
    return any(alias.lower() in low for alias in aliases)


def classify(feature, tenants: dict[str, list[str]]) -> tuple[str, str, list[str]]:
    """返回 (组, 客户名, 别名)。真值只用中文名。"""
    title = feature.title or ""
    rest = f"{feature.summary or ''}\n{feature.text or ''}"
    in_title = [name for name in tenants if name in title]
    in_rest = [name for name in tenants if name not in in_title and name in rest]
    if len(in_title) == 1:
        return "P", in_title[0], tenants[in_title[0]]
    if not in_title and len(in_rest) == 1:
        return "W", in_rest[0], tenants[in_rest[0]]
    if not in_title and not in_rest:
        return "N", "", []
    return "SKIP", "", ""


def keyword_decision(feature, index) -> tuple[bool, str]:
    """生产口径：调用真实的 match_tenant（带词边界 + 标题优先）。

    必须用真实实现。手写子串匹配会把 snapshot 里的 ps 判成宝胜，
    那样基线分数是假的，对比也就没有意义。
    """
    from src.domain.tenantmem.rules import match_tenant
    hit = match_tenant({"title": feature.title, "summary": feature.summary,
                        "text": feature.text}, index)
    return (hit is not None, hit.source if hit else "")


def collect(client: OVClient, tenants: dict[str, list[str]], users: list[str],
            cap: int) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {"P": [], "W": [], "N": []}
    seen: set[str] = set()
    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = entry.get("uri") or ""
            if not uri or uri in seen:
                continue
            seen.add(uri)
            try:
                body = client.read_content(user, uri)
            except OVError:
                continue
            feature = build_feature(entry, body)
            if not feature.title or len(feature.summary or "") < 8:
                continue
            group, name, aliases = classify(feature, tenants)
            if group == "SKIP" or len(groups[group]) >= cap:
                continue
            groups[group].append({"user": user, "group": group, "tenant": name,
                                  "aliases": aliases, "feature": feature})
    return groups


def describe_tenant(name: str, aliases: list[str], with_alias: bool) -> str:
    """客户的 criteria 描述。短码别名不写进去——对模型没有语义。"""
    if with_alias:
        long_aliases = [a for a in aliases if len(a) >= 4]
        label = f"{name}（{'、'.join(long_aliases)}）" if long_aliases else name
    else:
        label = name
    return f"{label}：该客户的业务需求、缺陷排查、联调或交付"


def ask_jev(provider: HttpJevProvider, feature, tenants: dict[str, list[str]],
            chosen: list[str], with_alias: bool = True) -> tuple[str, float, dict]:
    criteria = {name: describe_tenant(name, tenants[name], with_alias) for name in chosen}
    criteria[NONE_LABEL] = NONE_DESC
    state = {"title": feature.title or "", "summary": (feature.summary or "")[:800]}
    outcome = provider.ask_choice(state, "这条工程记忆属于哪个客户？", criteria)
    return outcome.choice, outcome.probability, dict(outcome.probabilities)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", default="alice,bob")
    parser.add_argument("--per-group", type=int, default=30)
    parser.add_argument("--cap", type=int, default=500)
    parser.add_argument("--max-tenants", type=int, default=6)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", default="data/experiment_attribution.json")
    args = parser.parse_args()

    tenants = load_tenants()
    users = [u.strip() for u in args.users.split(",") if u.strip()]
    print(f"租户词表 {len(tenants)} 个；扫描用户 {users}")

    client = OVClient(load_config())
    print("扫描记忆并分组（不调模型）…")
    groups = collect(client, tenants, users, args.cap)
    print(f"  P 标题出现客户名 {len(groups['P'])} 条")
    print(f"  W 仅正文出现     {len(groups['W'])} 条")
    print(f"  N 完全没出现     {len(groups['N'])} 条")

    counts: dict[str, int] = {}
    for group in ("P", "W"):
        for item in groups[group]:
            counts[item["tenant"]] = counts.get(item["tenant"], 0) + 1
    chosen = [name for name, _ in sorted(counts.items(), key=lambda kv: -kv[1])
              [:args.max_tenants]]
    print(f"候选客户 {len(chosen)}：{'、'.join(chosen)}")
    if not chosen:
        print("没有候选客户，无法实验")
        return 1

    provider = HttpJevProvider(
        base_url=os.environ.get("JEV_BASE_URL", "http://127.0.0.1:8788"),
        api_key=os.environ.get("JEV_API_KEY", ""), timeout=60)
    try:
        provider.health()
    except JevError as exc:
        print(f"Jev 不可用：{exc}")
        return 2

    from src.domain.tenantmem.rules import compile_tenants
    tenant_index = compile_tenants(tenants)

    random.seed(args.seed)
    report: dict = {"per_group": {}, "latency": [], "samples": [],
                    "keyword": {}, "chosen": chosen}
    print(f"\n调用 Jev（每组 {args.per_group} 条）…")
    for group in ("P", "W", "N"):
        pool = groups.get(group) or []
        picked = random.sample(pool, min(args.per_group, len(pool)))
        stats = {"n": 0, "correct": 0, "false_accept": 0, "none": 0, "errors": 0}
        kw = {"n": 0, "yes": 0}
        for item in picked:
            feature = item["feature"]
            started = time.time()
            try:
                choice, prob, _ = ask_jev(provider, feature, tenants, chosen)
            except JevError as exc:
                stats["errors"] += 1
                print(f"  ! {exc}")
                continue
            report["latency"].append(time.time() - started)
            stats["n"] += 1
            kw["n"] += 1
            kw_hit, kw_source = keyword_decision(feature, tenant_index)
            kw["yes"] += 1 if kw_hit else 0
            if group == "P" and choice == item["tenant"]:
                stats["correct"] += 1
            elif group == "W" and choice == item["tenant"]:
                stats["false_accept"] += 1
            elif choice == NONE_LABEL:
                stats["none"] += 1
            elif group == "N":
                stats["false_accept"] += 1
            report["samples"].append({"group": group, "truth": item["tenant"],
                                      "choice": choice, "prob": round(prob, 3),
                                      "title": (feature.title or "")[:46]})
        report["per_group"][group] = stats
        report["keyword"][group] = kw

    lat = sorted(report["latency"])
    if lat:
        print(f"\n延迟：中位 {lat[len(lat) // 2] * 1000:.0f}ms  "
              f"p95 {lat[max(0, int(len(lat) * 0.95) - 1)] * 1000:.0f}ms  共 {len(lat)} 次")

    print("\n=== Jev 语义判定 ===")
    for group in ("P", "W", "N"):
        stats = report["per_group"][group]
        n = stats["n"]
        if not n:
            continue
        if group == "P":
            print(f"  P 标题命中：选对 {stats['correct']}/{n} = {stats['correct'] / n:.0%}"
                  f"  （召回）")
        elif group == "W":
            print(f"  W 仅正文提及：仍判给该客户 {stats['false_accept']}/{n}"
                  f" = {stats['false_accept'] / n:.0%}  （误判，越低越好）")
        else:
            print(f"  N 完全不提：无中生有 {stats['false_accept']}/{n}"
                  f" = {stats['false_accept'] / n:.0%}  （误判，越低越好）")

    print("\n=== 确定性关键词法（生产现状，同批样本）===")
    for group in ("P", "W", "N"):
        row = report["keyword"][group]
        n = row["n"]
        if n:
            print(f"  {group} 组：判 YES {row['yes']}/{n} = {row['yes'] / n:.0%}")
    tp = report["keyword"]["P"]["yes"]
    fp = report["keyword"]["W"]["yes"] + report["keyword"]["N"]["yes"]
    if tp + fp:
        print(f"  → precision ≈ {tp / (tp + fp):.0%}；把 {fp} 条不该归的判成了归属")

    print("\n=== 概率分布（用于标定阈值）===")
    for group in ("P", "W", "N"):
        probs = sorted(s["prob"] for s in report["samples"] if s["group"] == group)
        if not probs:
            continue
        median = probs[len(probs) // 2]
        print(f"  {group}：min={probs[0]:.2f} 中位={median:.2f} max={probs[-1]:.2f}")
        for threshold in THRESHOLDS:
            ratio = sum(1 for p in probs if p >= threshold) / len(probs)
            print(f"        ≥{threshold:.1f}: {ratio:.0%}", end="")
        print()

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
