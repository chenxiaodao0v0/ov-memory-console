"""项目空间 · ACL 落地

一条规则 = 一个项目空间 = 一套 ACL。本模块只做一件事：把规则里配的成员表
**真正**落到 OpenViking 的目录 ACL 上，并且做得幂等。

**为什么必须 restricted**：实测 `viking://resources/tenants/星巴克` 的 ACL 是
`inherit`，继承到的是 `user:* manage` —— 也就是全账号任何人可读可改。
不打 restricted 的话，规则里配的成员表等于没写。

**为什么幂等很重要**：改成员后 `reindex` 整目录实测要 95 秒。如果每轮归集都
无脑重设 ACL + 重建索引，用户会以为控制台卡死。所以先比对 direct_entries，
一样就跳过；只有真的变了才写。

**实测结论（别再试错）**：
    - restricted 下 `inherited` 里仍会列出父级的 `user:* manage`，
      但 `effective` 只剩直接条目 —— 继承确实被切断，看 effective 才准。
    - **新建目录**的 ACL 在索引建立阶段就生效了，不需要额外 reindex；
      只有**已有目录**改成员才需要，否则搜索层还按旧权限命中。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from src.core.ovclient import OVClient, OVError

# 与 aclops.set_acl 默认一致：不继承父级，只认直接授权
ACL_MODE = "restricted"


@dataclass(frozen=True)
class AclOutcome:
    """一个空间设 ACL 的结果。"""

    uri: str
    changed: bool = False
    entries: tuple[tuple[str, str], ...] = ()   # (principal, level)
    error: str = ""


@dataclass
class ApplyReport:
    """一轮规则执行后，所有空间的 ACL 结果。"""

    outcomes: list[AclOutcome] = field(default_factory=list)
    acl_enabled: bool = True

    @property
    def changed(self) -> list[str]:
        return [o.uri for o in self.outcomes if o.changed]

    @property
    def failed(self) -> list[dict[str, str]]:
        return [{"uri": o.uri, "error": o.error} for o in self.outcomes if o.error]

    def to_dict(self) -> dict[str, Any]:
        return {
            "acl_enabled": self.acl_enabled,
            "spaces": len(self.outcomes),
            "changed": self.changed,
            "failed": self.failed,
        }


def _norm(entries: Iterable[dict[str, Any]]) -> tuple[tuple[str, str], ...]:
    """把 ACL 条目规范化成可比较的元组。

    必须排序：服务端返回顺序和配置顺序不一定一致，
    不排序会把「没变化」误判成「变了」，白白触发 95 秒重建。
    """
    pairs = {(str(e.get("principal") or ""), str(e.get("level") or ""))
             for e in entries or [] if isinstance(e, dict)}
    return tuple(sorted(pairs))


def require_acl_enabled(client: OVClient) -> None:
    """账号 ACL 未开启时直接报错，绝不静默放过。

    这是最危险的一类失败：ACL 关着的时候，`set_acl` 不报错、目录看起来也有
    ACL 记录，但**实际完全不生效** —— 看起来配好了，实际全账号可见。
    teams.py 对团队空间做了同样的守卫，规则引擎必须一致。
    """
    if client.acl_enabled():
        return
    raise OVError(
        409,
        "账号 ACL 未开启，项目空间的成员权限不会生效。"
        "请先在控制台「权限」页开启账号 ACL，再执行规则。",
    )


def ensure_space_dir(client: OVClient, key: str, uri: str) -> None:
    """建目录（幂等）并确保它已有索引上下文，否则 set_acl 会被服务端拒绝。

    服务端报 "ACL target has no context record; index it first" 就是缺这一步。
    """
    client.mkdir(key, uri)
    client.ensure_acl_target(key, uri)


def apply_rule_acl(client: OVClient, key: str, uri: str, rule: Any,
                   report: ApplyReport | None = None) -> AclOutcome:
    """把一个项目空间的 ACL 设成规则里配的样子。

    幂等：已一致就不调用 set_acl（省掉一次写锁争用）。
    失败只记录不抛——一个空间设失败不该让整轮归集回滚，用户要先拿到数据。
    """
    desired = rule.acl_entries()
    try:
        try:
            current = client.get_acl(key, uri)
        except OVError as exc:
            if "no context record" not in (exc.message or ""):
                raise
            ensure_space_dir(client, key, uri)
            current = client.get_acl(key, uri)

        if (current.get("acl_mode") == ACL_MODE
                and _norm(current.get("direct_entries") or []) == _norm(desired)):
            outcome = AclOutcome(uri=uri, changed=False, entries=_norm(desired))
        else:
            client.set_acl(key, uri, desired, acl_mode=ACL_MODE)
            outcome = AclOutcome(uri=uri, changed=True, entries=_norm(desired))
    except OVError as exc:
        outcome = AclOutcome(uri=uri, entries=_norm(desired),
                             error=f"{exc.status} {exc.message}")

    if report is not None:
        report.outcomes.append(outcome)
    return outcome


def apply_rule_acls(client: OVClient, key: str, spaces: dict[str, Any]) -> ApplyReport:
    """一轮执行：给规则的所有租户空间设 ACL。

    spaces 是 {uri: rule}。同一规则在多个租户下扇出时条目相同，
    这里不去重——每个目录都是独立的 ACL 对象，必须各设一次。
    """
    report = ApplyReport(acl_enabled=client.acl_enabled())
    for uri, rule in spaces.items():
        apply_rule_acl(client, key, uri, rule, report)
    return report


def reindex_space(client: OVClient, key: str, uri: str) -> None:
    """ACL 变更后重建索引，让检索层也用新权限。

    只在**已有目录改成员**时调用。新建目录不需要（实测 ACL 在索引建立阶段就生效）。
    整目录约 95 秒，调用方应放后台，不要阻塞接口。
    """
    try:
        client.reindex(key, uri)
    except OVError:
        # 重建失败不回滚 ACL：直读已经按新权限生效，检索层稍后重试即可
        pass


def acl_snapshot(client: OVClient, key: str, uris: Iterable[str]) -> dict[str, Any]:
    """规则卡片上的「当前谁能看」：批量取真实 ACL，不猜。"""
    rows = []
    for uri in uris:
        try:
            report = client.get_acl(key, uri)
            rows.append({
                "uri": uri,
                "acl_mode": report.get("acl_mode"),
                "direct": report.get("direct_entries") or [],
                "effective": report.get("effective_entries") or [],
            })
        except OVError as exc:
            rows.append({"uri": uri, "error": f"{exc.status} {exc.message}"})
    return {"rows": rows}
