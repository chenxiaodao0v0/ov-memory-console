"""项目内干系人（客户）回填。

**为什么不靠语义检索**：实测在项目记忆目录内按客户名检索，几乎没有区分度 ——
公司项目 aitr 的 80 条记忆，检索「乐高」「喜茶」「波司登」分别召回 49/49/48 条，
分数全挤在 0.57~0.79。因为这些记忆压根不提客户，中文专有名词对它们来说都差不多。

**字面证据才准**：本地 sbux-course-fix 的 6 条记忆，标题/正文里全部 literally 有
「星巴克」，命中率 100%；而 aitr 的 80 条大多不提客户 —— 判「通用」本来就是对的。

所以回填走**纯字符串匹配**（客户名 + 别名，ASCII 走词边界），零模型调用、瞬时完成。
判定时新写入的记忆已经带 tenant，这个回填是给**存量旧数据**补的。
"""

from __future__ import annotations

import re
from typing import Any

from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.project_service import _mention, _tenant_aliases
from src.domain.tenantmem.projects import (
    MEMORY_SUBDIR, list_projects, project_uri,
)

# 注意用 [ \t] 而不是 \s：\s 会把换行也吃掉，`tenant:` 空值行会连带
# 把下一行 `matched_alias: ...` 一起吞进去（实测踩过）。
_TENANT_LINE = re.compile(r"^[ \t]*tenant:.*$", re.M)


def stakeholders_for(body: str, customers: tuple[str, ...],
                     tenants: dict[str, list[str]]) -> str:
    """从正文里找出命中的客户，多值用「、」连接。空串 = 通用。"""
    hits = [customer for customer in customers
            if customer and _mention(body, customer, tenants)]
    return "、".join(hits)


def _rewrite_tenant(text: str, value: str) -> str:
    """只替换归属头里的 tenant 行，正文一个字不动。"""
    end = text.find("-->")
    if not text.startswith("<!-- memory-meta") or end < 0:
        return text
    head, tail = text[:end], text[end:]
    if _TENANT_LINE.search(head):
        head = _TENANT_LINE.sub(f"tenant: {value}".rstrip(), head, count=1)
    else:
        head = head.rstrip() + f"\n tenant: {value}"
    return head + tail


def backfill_project(client: OVClient, key: str, project_id: str,
                     *, dry_run: bool = False) -> dict[str, Any]:
    """按客户名回填一个项目里所有记忆的干系人。"""
    tenants = _tenant_aliases()
    project = next((p for p in list_projects(client, key)
                    if p.get("project_id") == project_id), None)
    if project is None:
        return {"project_id": project_id, "error": "项目不存在"}
    customers = tuple(project.get("customers") or ())
    if not customers:
        return {"project_id": project_id, "error": "该项目没有客户标签，无从回填"}

    folder = project_uri(project_id, MEMORY_SUBDIR)
    try:
        nodes = client.list_tree(key, folder)
    except OVError as exc:
        return {"project_id": project_id, "error": f"读目录失败 {exc.status}"}

    scanned = changed = hit = 0
    details: list[dict[str, str]] = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("isDir"):
            continue
        uri = str(node.get("uri") or "")
        name = uri.rsplit("/", 1)[-1]
        if not uri.endswith(".md") or name.startswith("."):
            continue
        try:
            text = client.read_uri(key, uri)
        except OVError:
            continue
        scanned += 1
        value = stakeholders_for(text, customers, tenants)
        if value:
            hit += 1
        current = ""
        head = text[: text.find("-->") + 3]
        match = re.search(r"^[ \t]*tenant:[ \t]*(.*)$", head, re.M)
        if match:
            current = match.group(1).strip()
        if value == current:
            continue
        changed += 1
        details.append({"file": name, "from": current, "to": value})
        if dry_run:
            continue
        try:
            client.write_text(key, uri, _rewrite_tenant(text, value))
        except OVError:
            changed -= 1
            details.pop()

    return {"project_id": project_id, "customers": list(customers),
            "scanned": scanned, "hit": hit, "changed": changed,
            "dry_run": dry_run, "details": details[:50]}


__all__ = ["backfill_project", "stakeholders_for"]
