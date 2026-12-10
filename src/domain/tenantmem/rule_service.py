"""租户记忆 · 规则执行编排

一条规则 = 一个项目空间。本模块把它跑起来：

    池子(个人记忆) → 预筛 → 匹配 → 写入租户下的项目目录 → 收紧 ACL → 记账

**为什么每条规则 × 每个租户单开一个批次**：`collect_row` 主键是
`(batch_id, uri)`，而一条记忆在多租户扇出时要写多份，同一批内必然撞主键。
拆成独立批次后落点天然隔离，撤销也能按批次精确回滚。

**为什么先预筛再读正文**：1000 条记忆逐条读正文，按单文件 2.4 秒算要 40 分钟。
先用文件名廉价预判，再用服务端 grep 捞正文关键词候选，实际读正文的通常只有几十条。

**只写项目空间，不写租户空间**：租户空间的归集是另一条路径（collect_user）。
一条记忆若同时命中租户规则和项目规则，租户空间那份要退化成脱敏摘要 ——
否则项目空间精心收紧的 ACL 会被租户空间的宽松副本抵消。这条由 collector 侧处理。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem import spaces as spaces_mod
from src.domain.tenantmem.collector import (
    TENANT_FILE, _write_with_retry, build_header, content_hash,
    now_stamp, parse_header, slug, tenant_uri,
)
from src.domain.tenantmem.features import build_feature, cheap_hit
from src.domain.tenantmem.rules_engine import Rule, match_rules, rule_hit

# 单次 grep 最多返回多少条候选。太小会漏，太大会把正文读爆。
GREP_LIMIT = 500
# 记忆文件在项目空间里的子目录。与 _tenant.md 分开，方便整目录重建索引。
ITEMS_SUBDIR = "memory"
# 服务账号不参与池子（它们是程序身份，个人记忆没有业务含义）
SERVICE_SUFFIXES = ("-svc", "svc-")


@dataclass
class RuleStats:
    """一次规则执行的统计。"""

    rule_id: str
    scanned: int = 0
    candidates: int = 0
    matched: int = 0
    copied: int = 0
    skipped: int = 0
    failed: int = 0
    results: list[Any] = field(default_factory=list)
    spaces: dict[str, int] = field(default_factory=dict)
    acl: list[Any] = field(default_factory=list)      # spaces.AclOutcome

    def acl_report(self) -> dict[str, Any]:
        """ACL 是否真的生效。failed 非空说明门没锁上，那批数据不该存在。"""
        return {
            "spaces": len(self.acl),
            "changed": [o.uri for o in self.acl if getattr(o, "changed", False)],
            "failed": [{"uri": o.uri, "error": o.error}
                       for o in self.acl if getattr(o, "error", "")],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id, "scanned": self.scanned,
            "candidates": self.candidates, "matched": self.matched,
            "copied": self.copied, "skipped": self.skipped,
            "failed": self.failed, "spaces": self.spaces,
            "samples": [
                {"title": r.title, "user_id": r.user_id, "target": r.target,
                 "tenant": r.tenant, "action": r.action, "error": r.error}
                for r in self.results[:50]
            ],
        }


def _recent(mod_time: str, since_days: int) -> bool:
    """按修改时间做粗过滤。解析不了就放过（宁可多读一条，不要漏）。"""
    if not since_days:
        return True
    try:
        stamp = datetime.fromisoformat(str(mod_time).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return True
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - stamp).days <= since_days


def _grep_uris(client: OVClient, user_id: str, needles: Iterable[str]) -> set[str]:
    """服务端 grep 预筛：一次调用找出正文含关键词的记忆。

    为什么不逐条读：实测 1377 条逐读要几分钟，grep 一次只要几秒。
    英文加词边界，否则 `anta` 会把 `santa` 也捞出来。
    """
    pieces = []
    for needle in needles:
        if not needle:
            continue
        if needle.isascii():
            pieces.append(rf"(?<![A-Za-z0-9]){re.escape(needle)}(?![A-Za-z0-9])")
        else:
            pieces.append(re.escape(needle))
    if not pieces:
        return set()
    try:
        key = client.user_key(user_id)
        result = client._request(
            "POST", "/api/v1/search/grep", key,
            body={"uri": f"viking://user/{user_id}/memories",
                  "pattern": "|".join(pieces), "node_limit": GREP_LIMIT,
                  "case_insensitive": True},
        )
    except OVError:
        return set()      # grep 不可用就退回文件名预筛，不影响主流程

    items = result if isinstance(result, list) else (
        (result or {}).get("matches") or (result or {}).get("results") or [])
    return {str(item.get("uri") or item.get("path") or "")
            for item in items if isinstance(item, dict)}


def _pool_users(client: OVClient, rule: Rule, users: list[str] | None) -> list[str]:
    """候选池里的人。规则配了 scope.users 就用它，否则全员（排除服务账号）。"""
    if rule.scope_users:
        return list(rule.scope_users)
    if users:
        return list(users)
    try:
        everyone = [str(u.get("user_id") or "") for u in client.users()]
    except OVError:
        return []
    return [uid for uid in everyone
            if uid and not any(s in uid.lower() for s in SERVICE_SUFFIXES)]


def scan_pool(client: OVClient, rule: Rule, users: list[str] | None = None,
              stats: RuleStats | None = None,
              cache: "FeatureCache | None" = None) -> list[Any]:
    """扫候选池，返回这条规则命中的记忆特征。

    两级预筛：
        1. 文件名/类别 —— 不读正文，最便宜
        2. 服务端 grep —— 只捞正文含关键词的 URI
    只有过了任一级的才读正文做完整判定；读到的特征进 cache，多条规则共享。

    注意 cheap_hit 必须捞 `any_of` 里的关键词，否则 needles 为空会对全量放行，
    预筛等于没做（实测踩过：1414 条全部读正文）。
    """
    stats = stats or RuleStats(rule_id=rule.id)
    needles = (rule.match.title_contains + rule.match.summary_contains
               + rule.match.text_contains)
    for any_of in rule.any_of:
        needles += any_of.title_contains + any_of.summary_contains + any_of.text_contains
    needles = [n for n in dict.fromkeys(needles) if n]

    hits: list[Any] = []
    for user_id in _pool_users(client, rule, users):
        try:
            entries = client.list_memories(user_id)
        except OVError:
            continue
        stats.scanned += len(entries)
        candidates = {e["uri"] for e in entries
                      if _recent(e.get("mod_time", ""), rule.since_days)
                      and cheap_hit(rule, e)}
        if needles:
            candidates |= {u for u in _grep_uris(client, user_id, needles) if u.endswith(".md")}

        for entry in entries:
            if entry["uri"] not in candidates:
                continue
            feature = cache.get(entry) if cache is not None else _read_feature(client, entry)
            if feature is None:
                continue
            stats.candidates += 1
            if rule_hit(rule, feature.match_input()):
                hits.append(feature)
        if rule.limit and len(hits) >= rule.limit:
            break
    if rule.limit:
        hits = hits[:rule.limit]
    stats.matched = len(hits)
    return hits


def _read_feature(client: OVClient, entry: dict[str, Any]) -> Any:
    """读正文并抽取统一特征。读失败返回 None（跳过这条，不中断整轮）。"""
    try:
        body = client.read_content(entry["user_id"], entry["uri"])
    except OVError:
        return None
    if not body:
        return None
    return build_feature(entry, body)


class FeatureCache:
    """批次内缓存：同一条记忆只读一次正文、只提取一次特征。

    为什么需要：`run_rules` 会按规则逐条扫同一个池子。不缓存的话，
    N 条规则 × M 条记忆 = N×M 次读正文（单条 0.27 秒），
    10 条规则跑 1000 条记忆就是半小时。
    实测 32 条抽样每条 0.27 秒，缓存对多规则场景是数量级的差别。

    作用域是「一次 run_rules 调用」，不做跨请求缓存——
    记忆正文随时会变，跨请求缓存只会让规则匹配到过期的摘要。
    """

    def __init__(self, client: OVClient) -> None:
        self.client = client
        self._data: dict[str, Any] = {}
        self.hits = 0
        self.misses = 0

    def get(self, entry: dict[str, Any]) -> Any:
        uri = str(entry.get("uri") or "")
        if uri in self._data:
            self.hits += 1
            return self._data[uri]
        self.misses += 1
        feature = _read_feature(self.client, entry)
        self._data[uri] = feature
        return feature

    def stats(self) -> dict[str, int]:
        return {"cached": len(self._data), "hits": self.hits, "misses": self.misses}


def _target_name(feature: Any) -> str:
    return f"{feature.user_id}-{slug(feature.title or 'untitled')}.md"


def _write_item(client: OVClient, key: str, space: str, feature: Any,
                rule: Rule, collected_at: str, dry_run: bool) -> Any:
    """把一条记忆写进项目空间。返回 EntryResult（action 已填好）。"""
    from src.domain.tenantmem.collector import EntryResult

    result = EntryResult(uri=feature.uri, user_id=feature.user_id,
                         tenant="", title=feature.title,
                         rule_id=rule.id, space_uri=space)
    filename = _target_name(feature)
    target = f"{space}/{ITEMS_SUBDIR}/{filename}"
    digest = content_hash(feature.text)

    existing = _read_existing(client, key, target)
    if existing:
        header = parse_header(existing)
        if header.get("source") == feature.uri:
            if header.get("content_hash") == digest:
                result.target = target
                result.action = "skipped"
                return result
        else:
            # 同名不同源：不同记忆标题相同（都叫 Summary）会互相覆盖
            target = f"{space}/{ITEMS_SUBDIR}/{filename[:-3]}-{digest[-8:]}.md"
            existing = _read_existing(client, key, target)

    result.target = target
    if dry_run:
        result.action = "copied"
        return result
    header = build_header(owner=feature.user_id, source=feature.uri,
                          category=feature.category, tenant=rule.name or rule.id,
                          matched_alias=rule.id, collected_at=collected_at,
                          digest=digest, matched_in="rule")
    try:
        _write_with_retry(client, key, target, header + feature.text)
    except OVError as exc:
        result.action = "error"
        result.error = f"写副本失败：{exc}"
        return result
    result.action = "copied"
    return result


def _read_existing(client: OVClient, key: str, uri: str) -> str:
    try:
        return client.read_uri(key, uri)
    except OVError:
        return ""


def run_rule(client: OVClient, rule: Rule, store: Any = None, *,
             dry_run: bool = True, users: list[str] | None = None,
             collected_at: str = "",
             cache: "FeatureCache | None" = None) -> dict[str, Any]:
    """执行一条规则。每条规则 × 每个租户一个批次。

    真实执行前先确认账号 ACL 已开启 —— 否则配了成员也不生效，且不会报错。
    """
    stamp = collected_at or now_stamp()
    stats = RuleStats(rule_id=rule.id)

    if not dry_run:
        spaces_mod.require_acl_enabled(client)

    hits = scan_pool(client, rule, users, stats, cache)
    key, _ = client.admin_key()

    for tenant in rule.tenants:
        space = tenant_uri(tenant, rule.output)
        batch_id = 0
        count = 0

        if not dry_run:
            # **先锁门，再搬东西。** 顺序反过来会留一个真实的安全窗口：
            # 实测刚写完 20 个文件时立刻 set_acl 会被 "409 lock acquire timed out"
            # 拒绝（OV 还在建语义索引），目录仍是 inherit=user:* manage，
            # 这段时间局外人直读和检索都能拿到数据。
            client.mkdir(key, space)
            spaces_mod.ensure_space_dir(client, key, space)
            outcome = spaces_mod.apply_rule_acl(client, key, space, rule)
            stats.acl.append(outcome)
            if outcome.error:
                # 门没锁上就不搬：宁可不写，也不留一批全员可见的副本
                stats.spaces[space] = 0
                continue

        if store is not None and not dry_run:
            batch_id = store.start_batch(mode="rule", user_id="",
                                         started_at=stamp, rule_id=rule.id,
                                         space_uri=space)
        try:
            for feature in hits:
                result = _write_item(client, key, space, feature, rule, stamp, dry_run)
                result.tenant = tenant
                stats.results.append(result)
                for name in ("copied", "skipped", "error"):
                    if result.action == name:
                        attr = "failed" if name == "error" else name
                        setattr(stats, attr, getattr(stats, attr) + 1)
                        break
                if result.action == "copied":
                    count += 1
                if batch_id:
                    store.record_row(batch_id, result, recorded_at=stamp)
        finally:
            if batch_id:
                store.finish_batch(batch_id, status="done",
                                   stats={"copied": count}, finished_at=now_stamp())
        stats.spaces[space] = count

    return {"dry_run": dry_run, "stats": stats.to_dict(), "acl": stats.acl_report()}


def run_rules(client: OVClient, rules: list[Rule], store: Any = None, *,
              dry_run: bool = True, users: list[str] | None = None) -> dict[str, Any]:
    """按顺序跑多条规则。单条失败不影响其他规则——半成功比全失败好排查。

    整轮共用一个 FeatureCache：多条规则扫同一个池子时，同一条记忆只读一次正文。
    """
    out = []
    cache = FeatureCache(client)
    for rule in rules:
        if not rule.enabled:
            continue
        try:
            out.append({"rule_id": rule.id, **run_rule(client, rule, store,
                                                       dry_run=dry_run, users=users,
                                                       cache=cache)})
        except OVError as exc:
            out.append({"rule_id": rule.id, "error": f"{exc.status} {exc.message}"})
    return {"dry_run": dry_run, "rules": out, "cache": cache.stats()}


def space_index_uri(tenant: str, rule: Rule) -> str:
    """项目空间里的索引文件（规则卡片在 OV 侧的落点）。"""
    return tenant_uri(tenant, rule.output, TENANT_FILE)
