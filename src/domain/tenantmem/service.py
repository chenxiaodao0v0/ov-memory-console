"""租户记忆归集 · 编排层

两件事：
  1. 跑一次归集（真正写入时开批次，逐条记账）
  2. 撤销一个批次

撤销的语义是「把这次复制出去的副本删掉」，不是「恢复原状」——
源记忆从头到尾没被动过，所以没有需要恢复的东西。
"""

from __future__ import annotations

import threading
from typing import Any

from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.collector import (
    collect_user, delete_with_retry, list_memory_files,
    now_stamp, rebuild_tenant_index, tenant_uri,
)
from src.domain.tenantmem.store import TenantMemoryStore

# 删除是 OV 侧的慢操作：每个文件约 7 秒，20 个就是两分多钟。
# 并发**没有帮助**——OV 有全局写锁，请求会被排队（实测 8 路并发反而更慢）。
# 所以只能异步：接口立刻返回，前端轮询批次状态。


def _aliases_for(index: Any, tenant: str) -> list[str]:
    """从编译好的租户索引里取某租户的别名（用来重建 _tenant.md）。"""
    if index is None:
        return []
    return [alias for alias, name in getattr(index, "aliases", ()) if name == tenant and alias != tenant]


def run_collect(client: OVClient, user_id: str, index: Any,
                store: TenantMemoryStore | None, *,
                limit: int = 0, dry_run: bool = True,
                rewrite_index: bool = True) -> dict[str, Any]:
    """跑一次归集。

    dry_run=True 时不开批次、不写任何文件；
    dry_run=False 时开批次，边写边记账（中途失败也能撤）。
    """
    key, _ = client.admin_key()
    stamp = now_stamp()

    if dry_run or store is None:
        stats = collect_user(client, key, user_id, index,
                             limit=limit, dry_run=True, collected_at=stamp)
        return {
            "dry_run": True,
            "batch_id": 0,
            "stats": stats.to_dict(),
            "samples": _samples(stats),
            "tenants": _tenants_of(stats),
        }

    batch_id = store.start_batch(mode="apply", user_id=user_id, started_at=stamp)

    def on_result(result: Any) -> None:
        store.record_row(batch_id, result, recorded_at=stamp)

    try:
        stats = collect_user(client, key, user_id, index, limit=limit,
                             dry_run=False, collected_at=stamp, on_result=on_result,
                             rewrite_index=rewrite_index)
    except Exception:
        store.finish_batch(batch_id, status="failed", stats={}, finished_at=now_stamp())
        raise

    store.finish_batch(batch_id, status="done", stats=stats.to_dict(),
                       finished_at=now_stamp())
    return {
        "dry_run": False,
        "batch_id": batch_id,
        "stats": stats.to_dict(),
        "samples": _samples(stats),
        "tenants": _tenants_of(stats),
    }


def _tenants_of(stats: Any) -> list[str]:
    """本轮真正写进去的租户（用于统一重建索引）。"""
    return sorted({r.tenant for r in stats.results
                   if r.tenant and r.action in ("copied", "skipped")})


def _samples(stats: Any, limit: int = 50) -> list[dict[str, Any]]:
    return [
        {"tenant": r.tenant, "action": r.action, "title": r.title,
         "target": r.target, "matched_in": r.matched_in, "error": r.error}
        for r in stats.results[:limit]
    ]


def rollback_batch(client: OVClient, store: TenantMemoryStore, batch_id: int,
                   index: Any = None) -> dict[str, Any]:
    """撤销一个批次：删掉它复制出去的副本，并按实际目录重建索引。

    幂等：已撤销过的批次再撤销返回 `already`，不会重复删。
    """
    batch = store.get_batch(batch_id)
    if not batch:
        raise OVError(404, f"批次 {batch_id} 不存在")
    if batch.get("status") == "rolled_back":
        return {"batch_id": batch_id, "already": True,
                "deleted": 0, "missing": 0, "failed": []}

    key, _ = client.admin_key()
    rows = store.rows_of(batch_id)

    deleted: list[str] = []
    missing: list[str] = []
    failed: list[dict[str, str]] = []
    tenants: set[str] = set()
    by_tenant: dict[str, set[str]] = {}

    for row in rows:
        if row.get("action") != "copied" or not row.get("target"):
            continue
        tenant = row.get("tenant") or ""
        if not tenant:
            continue
        tenants.add(tenant)
        name = row["target"].rsplit("/", 1)[-1]
        by_tenant.setdefault(tenant, set()).add(name)

    for tenant in sorted(tenants):
        for name in sorted(by_tenant.get(tenant, set())):
            target = tenant_uri(tenant, "memory", name)
            outcome = delete_with_retry(client, key, target)
            if outcome == "deleted":
                deleted.append(target)
            elif outcome == "missing":
                missing.append(target)
            else:
                failed.append({"target": target, "error": "删除失败"})

    # 索引按实际目录重建：比从旧索引里删行可靠
    for tenant in sorted(tenants):
        try:
            rebuild_tenant_index(client, key, tenant, _aliases_for(index, tenant))
        except OVError as exc:
            failed.append({"tenant": tenant, "error": str(exc)})

    # 有残留就别标成已撤销——留 partial，允许再撤一次把剩下的删干净
    status = "rolled_back" if not failed else "partial"
    store.set_status(batch_id, status)
    return {
        "batch_id": batch_id,
        "already": False,
        "deleted": len(deleted),
        "missing": len(missing),
        "tenants": sorted(tenants),
        "failed": failed,
        "status": status,
    }


def start_rollback(client: OVClient, store: TenantMemoryStore, batch_id: int,
                   index: Any = None) -> dict[str, Any]:
    """启动撤销（异步）。立刻返回，实际删除在后台线程跑。

    为什么异步：OV 删除每个文件约 7 秒，一批 20 个要两分多钟。
    同步接口会让浏览器等到超时，用户以为卡死。
    前端改为轮询 /api/tenant/batches 看状态从 rolling_back 变成 rolled_back。
    """
    batch = store.get_batch(batch_id)
    if not batch:
        raise OVError(404, f"批次 {batch_id} 不存在")
    status = batch.get("status")
    if status == "rolled_back":
        return {"batch_id": batch_id, "already": True}
    if status == "rolling_back":
        return {"batch_id": batch_id, "running": True}

    store.set_status(batch_id, "rolling_back")

    def worker() -> None:
        try:
            rollback_batch(client, store, batch_id, index)
        except Exception:                                    # noqa: BLE001
            store.set_status(batch_id, "failed")

    threading.Thread(target=worker, name=f"tenant-rollback-{batch_id}",
                     daemon=True).start()
    return {"batch_id": batch_id, "started": True}
