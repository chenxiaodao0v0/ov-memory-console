"""租户记忆归集 · 定时调度

**默认关闭，由用户在控制台手动开启。**

为什么不默认开：归集会把个人记忆复制到团队可见的空间，这是有外部影响的动作，
什么时候开始应该由人决定，而不是装好就自动跑。

开关与间隔存在 config.json（`tenant_memory_enabled` / `tenant_memory_interval_hours`），
控制台重启后状态还在。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.collector import rebuild_tenant_index
from src.domain.tenantmem.rules import compile_tenants
from src.domain.tenantmem.service import run_collect
from src.domain.tenantmem.store import TenantMemoryStore

# 默认每天一次。归集本身不紧急，跑太勤只会让 OpenViking 一直忙。
DEFAULT_INTERVAL_SECONDS = 24 * 3600

# 启动后先等一会儿，避开控制台刚起来时的一堆初始化请求
WARMUP_SECONDS = 120

# 定时任务不碰服务账号（svc-），它们不是人，没有"个人记忆"要归集
SKIP_PREFIX = "svc-"

# 一轮写完一批副本后，OpenViking 还要为这些新文件建索引。
# 这段时间去写 _tenant.md 必然撞 409（实测重试 15 秒也不够）。
# 所以索引重排放到"稍后"，等 OV 闲下来再做，不阻塞这一轮的结果。
REINDEX_DELAY_SECONDS = 90


class TenantScheduler:
    """后台定时归集。一次跑完所有候选成员，逐个归集。"""

    def __init__(self, client: OVClient, store: TenantMemoryStore,
                 tenants_provider: Callable[[OVClient], dict[str, list[str]]],
                 *, interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
                 enabled: bool = False) -> None:
        self.client = client
        self.store = store
        self.tenants_provider = tenants_provider
        self.interval_seconds = max(300, int(interval_seconds or DEFAULT_INTERVAL_SECONDS))
        self.enabled = bool(enabled)
        self.running = False
        self.last_run_at = ""
        self.last_report: dict[str, Any] = {}
        self.next_run_at = 0.0
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()

    # ---- 对外 ----

    def start(self) -> None:
        """启后台线程（只启一次）。线程常驻，跑不跑看 enabled。"""
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="tenant-scheduler",
                                        daemon=True)
        self._thread.start()

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "running": self.running,
            "interval_hours": round(self.interval_seconds / 3600, 2),
            "last_run_at": self.last_run_at,
            "next_run_at": (time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.next_run_at))
                            if self.next_run_at else ""),
            "last_report": self.last_report,
        }

    def set_enabled(self, enabled: bool, *, interval_hours: float | None = None) -> dict[str, Any]:
        """开关。开启时把下一轮排到"稍后"，不会立刻跑（避免用户点一下就卡住）。"""
        with self._lock:
            was = self.enabled
            self.enabled = bool(enabled)
            if interval_hours is not None:
                self.interval_seconds = max(300, int(float(interval_hours) * 3600))
            if self.enabled and not was:
                self.next_run_at = time.time() + WARMUP_SECONDS
            if not self.enabled:
                self.next_run_at = 0.0
        self._wake.set()
        return self.status()

    # ---- 内部 ----

    def _loop(self) -> None:
        first = True
        while True:
            # 首轮等一会，之后按间隔等；开关变化会提前唤醒重算
            wait = WARMUP_SECONDS if first else max(1, int(self.next_run_at - time.time()))
            first = False
            if not self.enabled:
                wait = 300
            self._wake.wait(timeout=min(wait, 3600))
            self._wake.clear()
            if not self.enabled:
                continue
            if self.next_run_at and time.time() < self.next_run_at:
                continue
            self.next_run_at = time.time() + self.interval_seconds
            try:
                self.run_once()
            except Exception:                                # noqa: BLE001
                # 定时任务不该因为一次失败就死掉
                self.last_report = {"error": "本轮失败，下一轮重试"}

    def _schedule_reindex(self, tenants: list[str], index: Any) -> None:
        """延迟重建租户索引。失败只记日志，下一轮会再触发。"""
        def worker() -> None:
            time.sleep(REINDEX_DELAY_SECONDS)
            for tenant in tenants:
                for attempt in range(3):
                    try:
                        aliases = [a for a, name in index.aliases
                                   if name == tenant and a != tenant]
                        rebuild_tenant_index(self.client, self._admin_key(), tenant, aliases)
                        break
                    except Exception:                        # noqa: BLE001
                        time.sleep(20 * (attempt + 1))

        threading.Thread(target=worker, name="tenant-reindex", daemon=True).start()

    def rebuild_indexes(self, tenants: list[str] | None = None) -> dict[str, Any]:
        """立刻重建索引（给「刷新索引」按钮用）。失败会返回错误，不静默。"""
        index = compile_tenants(self.tenants_provider(self.client) or {})
        targets = list(tenants or [])
        if not targets:
            return {"rebuilt": [], "errors": ["没有指定租户"]}
        rebuilt: list[str] = []
        errors: list[str] = []
        for tenant in targets:
            try:
                aliases = [a for a, name in index.aliases if name == tenant and a != tenant]
                rebuild_tenant_index(self.client, self._admin_key(), tenant, aliases)
                rebuilt.append(tenant)
            except Exception as exc:                         # noqa: BLE001
                errors.append(f"{tenant}: {str(exc)[:120]}")
        return {"rebuilt": rebuilt, "errors": errors}

    def _admin_key(self) -> str:
        key, _ = self.client.admin_key()
        return key

    def candidates(self) -> list[str]:
        """参与归集的成员：有钥匙、不是服务账号。"""
        try:
            users = self.client.users()
        except OVError:
            return []
        out = []
        for item in users:
            uid = str(item.get("user_id") or "").strip()
            if not uid or uid.startswith(SKIP_PREFIX):
                continue
            if item.get("has_key") is False:
                continue
            out.append(uid)
        return out

    def run_once(self, users: list[str] | None = None) -> dict[str, Any]:
        """跑一轮：逐个成员归集。单人失败不影响其他人。"""
        if self.running:
            return {"skipped": "上一轮还在跑"}
        with self._lock:
            self.running = True
        try:
            targets = users if users is not None else self.candidates()
            index = compile_tenants(self.tenants_provider(self.client) or {})
            per_user: list[dict[str, Any]] = []
            touched: set[str] = set()
            for uid in targets:
                try:
                    # rewrite_index=False：一轮里多个成员会命中同一个租户，
                    # 每人都写一遍 _tenant.md 必然撞 409（实测 3 人失败）。
                    # 攒到最后统一重建一次。
                    result = run_collect(self.client, uid, index, self.store,
                                         limit=0, dry_run=False, rewrite_index=False)
                    stats = result.get("stats", {})
                    touched.update(result.get("tenants") or [])
                    per_user.append({"user_id": uid,
                                     "batch_id": result.get("batch_id"),
                                     "stats": stats})
                except Exception as exc:                     # noqa: BLE001
                    per_user.append({"user_id": uid, "error": str(exc)[:200]})

            # 索引重排交给后台延迟任务：刚写完副本时 OV 还在建索引，
            # 这时候写 _tenant.md 一定 409，等它闲下来再排。
            if touched:
                self._schedule_reindex(sorted(touched), index)
            self.last_run_at = time.strftime("%Y-%m-%dT%H:%M:%S")
            self.last_report = {
                "users": len(targets),
                "collected": sum(1 for item in per_user
                                 if (item.get("stats") or {}).get("copied")),
                "copied": sum((item.get("stats") or {}).get("copied", 0) for item in per_user),
                "failed": sum(1 for item in per_user if item.get("error")),
                "tenants": sorted(touched),
                "reindex_queued": bool(touched),
                "detail": per_user,
            }
            return self.last_report
        finally:
            with self._lock:
                self.running = False
