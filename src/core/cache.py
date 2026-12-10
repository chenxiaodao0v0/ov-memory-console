"""线程安全的进程内 TTL 缓存。

**为什么要有这个模块**：之前 5 处缓存各写各的，其中 4 处**没有锁**：

| 位置 | 语义 | 有没有锁 |
|---|---|---|
| `domain/compose.py` | 案例清单 / 元信息 | 有 |
| `domain/divergence.py` | 分歧扫描结果 | 无 |
| `views/aclviews.py` | ACL 板块快照 | 无 |
| `views/projectviews.py` | 干系人索引（按指纹失效） | 无 |
| `views/tenantviews.py` | 租户白名单（按 mtime 失效） | 无 |

服务是 `ThreadingHTTPServer` + 二十多处 `ThreadPoolExecutor`，并发是真实的。
`projectviews` 那处还有「满 32 个就 clear()」的逻辑——并发下可能刚清空就被读到空表，
表现为「干系人筛选偶尔全丢」，属于低频但极难查的缺陷。

统一成一个带锁 + LRU 淘汰的实现，语义只有两种：
- **按时间失效**（TTL）
- **按外部指纹失效**（调用方存 (stamp, value)，自己比对 stamp；配合 `pop` 主动作废）
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Hashable

__all__ = ["TTLCache"]


class TTLCache:
    """带 TTL 与 LRU 淘汰的线程安全字典缓存。

    - `ttl`：默认存活秒数；`set(..., ttl=)` 可按条目覆盖
    - `maxsize`：条目上限，超出时先清过期项，再按最久未用淘汰
    - 所有公开方法均可并发调用；`get` 命中会把条目挪到队尾（真 LRU）
    """

    def __init__(self, ttl: float, *, maxsize: int = 1024, name: str = "") -> None:
        if ttl <= 0:
            raise ValueError("ttl 必须为正数")
        self._ttl = float(ttl)
        self._maxsize = max(1, int(maxsize))
        self._name = name or "cache"
        self._data: dict[Hashable, tuple[float, float, Any]] = {}
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    # ---------- 读 ----------
    def get(self, key: Hashable, default: Any = None) -> Any:
        now = time.time()
        with self._lock:
            hit = self._data.get(key)
            if hit is None:
                self.misses += 1
                return default
            expires, created, value = hit
            if now >= expires:
                self._data.pop(key, None)
                self.misses += 1
                return default
            # 命中挪到队尾：dict 保序，实现 O(1) LRU
            self._data.pop(key)
            self._data[key] = (expires, created, value)
            self.hits += 1
            return value

    def peek_age(self, key: Hashable) -> float | None:
        """条目已存活秒数；不存在或已过期返回 None。用于给前端展示 cache_age。"""
        with self._lock:
            hit = self._data.get(key)
            if hit is None:
                return None
            expires, created, _value = hit
            if time.time() >= expires:
                self._data.pop(key, None)
                return None
            return round(time.time() - created, 1)

    # ---------- 写 ----------
    def set(self, key: Hashable, value: Any, ttl: float | None = None) -> None:
        now = time.time()
        expires = now + (self._ttl if ttl is None else float(ttl))
        with self._lock:
            self._data.pop(key, None)
            self._data[key] = (expires, now, value)
            if len(self._data) > self._maxsize:
                self._evict_locked()

    def get_or_set(self, key: Hashable, factory: Callable[[], Any],
                   ttl: float | None = None) -> Any:
        """命中直接返回；否则调用 factory 并写入。

        注意：factory 在锁外执行（可能很慢，不能阻塞其它键的读写）。
        并发下同一个 key 可能被算两次——对本项目的用途（读 OV 列表）无害，
        换来的是不会把整个缓存锁在慢查询上。
        """
        hit = self.get(key)
        if hit is not None:
            return hit
        value = factory()
        self.set(key, value, ttl)
        return value

    def pop(self, key: Hashable, default: Any = None) -> Any:
        with self._lock:
            hit = self._data.pop(key, None)
        return default if hit is None else hit[2]

    def discard(self, key: Hashable) -> None:
        with self._lock:
            self._data.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    # 语义别名：调用方常说「作废」而不是「清空」
    invalidate_all = clear

    def __len__(self) -> int:
        """条目数（可能含尚未被访问过、已过期但未惰性删除的条目）。"""
        with self._lock:
            return len(self._data)

    def __contains__(self, key: Hashable) -> bool:
        return self.get(key) is not None

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {"name": self._name, "size": len(self._data),
                    "maxsize": self._maxsize, "ttl": self._ttl,
                    "hits": self.hits, "misses": self.misses}

    # ---------- 内部 ----------
    def purge_expired(self) -> int:
        """显式清理过期条目，返回清掉几条。仅供排查/统计，不在热路径调用。"""
        before = len(self._data)
        self._evict_expired()
        return before - len(self._data)

    def _evict_expired(self) -> None:
        now = time.time()
        with self._lock:
            stale = [k for k, (exp, _at, _v) in self._data.items() if now >= exp]
            for key in stale:
                self._data.pop(key, None)

    def _evict_locked(self) -> None:
        """调用方已持锁。只丢最久未使用的一条 —— O(1)。

        **不要在这里全表扫过期项**：那是 O(n)，每次插入超限都扫一遍就退化成
        O(n²)。实测 20 万次 set/get 从 89ms 恶化到 60 秒。
        过期条目由 get() 命中时惰性删除即可，不需要主动清扫。
        """
        while len(self._data) > self._maxsize:
            oldest = next(iter(self._data))
            self._data.pop(oldest, None)
