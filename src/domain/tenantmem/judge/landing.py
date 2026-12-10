"""项目判定引擎 · landing（自 project_service.py 拆出）。"""

from __future__ import annotations

from src.core.ovclient import OVClient, OVError
from typing import Any
from src.domain.tenantmem.collector import _write_with_retry, build_header, content_hash, now_stamp
from src.domain.tenantmem.projects import MEMORY_SUBDIR, ensure_owned_space, project_uri, slug_for_memory
from .models import MemoryDecision


def _store(client: OVClient, key: str, project_id: str, item: dict[str, Any],
           feature: Any, decision: MemoryDecision) -> bool:
    """写进项目目录。ACL 在项目创建时已设好，新文件自动继承。"""
    uri = f"{project_uri(project_id, MEMORY_SUBDIR)}/{slug_for_memory(item['user'], feature.uri, feature.title)}"
    return _write_memory(client, key, uri, item, feature, decision,
                         tenant=str(decision.stakeholder or ""), matched=project_id)


def _store_to_landing(client: OVClient, key: str, admin: str, item: dict[str, Any],
                      feature: Any, decision: MemoryDecision) -> bool:
    """写进收件箱。这些空间要现场建目录并收紧 ACL。"""
    if not decision.landing_uri:
        return False
    outcome = ensure_owned_space(client, key, decision.landing_uri, admin)
    if outcome.error:
        return False
    uri = f"{decision.landing_uri}/{slug_for_memory(item['user'], feature.uri, feature.title)}"
    matched = "、".join(decision.customers or decision.products) or "unlabelled"
    return _write_memory(client, key, uri, item, feature, decision,
                         tenant=matched, matched=matched)


def _write_memory(client: OVClient, key: str, uri: str, item: dict[str, Any],
                  feature: Any, decision: MemoryDecision, *, tenant: str,
                  matched: str) -> bool:
    header = build_header(
        owner=item["user"], source=feature.uri, category=feature.category,
        tenant=tenant, matched_alias=matched,
        collected_at=now_stamp(), digest=content_hash(item["body"]),
        # 文件头记下判定来源与置信度：auto 还是待复核，事后能追溯
        matched_in=f"{decision.stage}:{decision.probability:.2f}"
                   f"{'/review' if decision.decision == 'review' else ''}")
    body = f"{header}# {feature.title}\n\n{item['body'][:4000]}\n"
    try:
        _write_with_retry(client, key, uri, body)
        return True
    except OVError:
        return False
