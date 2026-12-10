"""收件箱处理：把「客户明确、项目未定」的记忆归入项目，或者丢弃。

收件箱只是暂存区，光能看不能动就没意义 —— 这里补上两个动作：

  · 归入项目：复制到 `projects/<项目>/memory/`，改归属头（matched_alias /
    matched_in 标成手工归入），成功后再删源文件。**先写后删**：写失败就保留，
    不会出现「源删了、目标没写成」的丢数据。
  · 丢弃：直接删。用于判定错误、或者内容无价值的副本。

为什么不做「移动」语义的原子操作：OV 没有 rename/move 接口，只能读-写-删。
所以顺序必须是 read → write（带 409 重试）→ delete。
"""

from __future__ import annotations

from typing import Any, Iterable

from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.collector import _write_with_retry
from src.domain.tenantmem.projects import (
    MEMORY_SUBDIR,
    inbox_uri,
    load_project,
    project_uri,
)

MANUAL_MOVED_IN = "manual:inbox-move"


def _retarget(text: str, project_id: str, customer: str) -> str:
    """改写归属头：matched_alias 指向新项目，tenant 空则补成客户名。"""
    if not text.startswith("<!-- memory-meta"):
        return text
    end = text.find("-->")
    if end < 0:
        return text
    fields: dict[str, str] = {}
    order: list[str] = []
    for line in text[len("<!-- memory-meta"):end].splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        if key not in fields:
            order.append(key)
        fields[key] = value.strip()
    fields["matched_alias"] = project_id
    fields["matched_in"] = MANUAL_MOVED_IN
    if not fields.get("tenant"):
        fields["tenant"] = customer
    head = "\n".join(f" {key}: {fields[key]}" for key in order)
    return f"<!-- memory-meta\n{head}\n-->" + text[end + len("-->"):]


def _check_uris(customer: str, uris: Iterable[str]) -> list[str]:
    base = inbox_uri(customer) + "/"
    checked: list[str] = []
    for uri in uris:
        text = str(uri or "").strip()
        if not text:
            continue
        if not text.startswith(base):
            raise OVError(400, f"不是该客户收件箱里的记忆：{text}")
        checked.append(text)
    if not checked:
        raise OVError(400, "没有选中任何记忆")
    return checked


def move_to_project(client: OVClient, key: str, customer: str,
                    uris: Iterable[str], project_id: str) -> dict[str, Any]:
    """把收件箱里的记忆归入某个项目。先写后删，单条失败不影响其它条。"""
    project = load_project(client, key, project_id)
    if project is None:
        raise OVError(400, f"项目不存在：{project_id}")
    checked = _check_uris(customer, uris)
    target_dir = project_uri(project_id, MEMORY_SUBDIR)
    try:
        client.mkdir(key, target_dir)
    except OVError:
        pass                                    # 已存在即可

    moved: list[str] = []
    failed: list[dict[str, str]] = []
    for uri in checked:
        name = uri.rsplit("/", 1)[-1]
        target = f"{target_dir}/{name}"
        try:
            text = client.read_uri(key, uri)
            _write_with_retry(client, key, target, _retarget(text, project_id, customer))
        except OVError as exc:
            failed.append({"uri": uri, "error": f"{exc.status} {exc.message}"[:120]})
            continue
        try:
            client.delete_path(key, uri, recursive=False)
        except OVError as exc:
            # 目标已经写好，源删不掉顶多重复出现 —— 报告出来，不算丢失
            failed.append({"uri": uri, "error": f"已归入但删除源失败：{exc.status}"})
            continue
        moved.append(uri)
    return {"moved": moved, "failed": failed,
            "customer": customer, "project_id": project_id}


def discard(client: OVClient, key: str, customer: str,
            uris: Iterable[str]) -> dict[str, Any]:
    """丢弃收件箱里的记忆副本。"""
    checked = _check_uris(customer, uris)
    removed: list[str] = []
    failed: list[dict[str, str]] = []
    for uri in checked:
        try:
            client.delete_path(key, uri, recursive=False)
        except OVError as exc:
            failed.append({"uri": uri, "error": f"{exc.status} {exc.message}"[:120]})
            continue
        removed.append(uri)
    return {"removed": removed, "failed": failed, "customer": customer}


__all__ = ["MANUAL_MOVED_IN", "discard", "move_to_project"]
