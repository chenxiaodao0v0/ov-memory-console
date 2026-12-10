"""租户记忆页的服务端接口。

一期只做租户维度：看得见「哪些客户有记忆、各有多少条、谁贡献的」，
以及能手动触发一次归集（默认 dry-run）。

数据来源是 `viking://resources/tenants/` 下的实际文件，
不另存一份状态——目录即事实，避免缓存和现实不一致。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from src.core.cache import TTLCache
from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.collector import (
    COLLECT_ROOT, MEMORY_SUBDIR, TENANT_FILE, parse_header, tenant_uri,
)
from src.domain.tenantmem.rules import compile_tenants
from src.domain.tenantmem.scheduler import TenantScheduler
from src.domain.tenantmem.distill_projects import PROJECTS_SUBDIR, distill_tenant
from src.domain.tenantmem.service import run_collect, start_rollback
from src.domain.tenantmem.store import TenantMemoryStore
from src.paths import DATA, ROOT

logger = logging.getLogger(__name__)

# 白名单按 config.json 的 mtime 失效；TTL 只作兜底（防止长期不刷新）
_WHITELIST_CACHE = TTLCache(300, maxsize=4, name="tenant.whitelist")
_WHITELIST_KEY = "whitelist"


def _config_path() -> Any:
    return ROOT / "config.json"


# 容器里 /app/config.json 是 Secret 只读挂载，改不了文件；用这个环境变量注入
# 整张白名单（JSON），与 OV_VLM_* 一类配置同风格。
TENANTS_ENV = "OV_TENANT_TENANTS"


def _tenants_from_env() -> dict[str, list[str]] | None:
    """环境变量里的白名单；没配或格式不对返回 None（回落到文件）。"""
    raw = str(os.environ.get(TENANTS_ENV) or "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("%s 不是合法 JSON，已忽略", TENANTS_ENV)
        return None
    if not isinstance(parsed, dict) or not parsed:
        return None
    out: dict[str, list[str]] = {}
    for name, aliases in parsed.items():
        key = str(name).strip()
        if not key:
            continue
        out[key] = [str(a).strip() for a in (aliases or []) if str(a).strip()]
    return out or None


def _tenants(client: OVClient) -> dict[str, list[str]]:
    """租户白名单：环境变量 > config.json > 内置兜底。

    注意：Config 是 frozen 的，启动后改不了内存值。所以这里直接读文件，
    用 mtime 做缓存——界面上加了租户，下一次归集立刻生效，不用重启控制台。
    """
    from_env = _tenants_from_env()
    if from_env is not None:
        # 环境变量是部署期事实，不参与 mtime 缓存
        return dict(from_env)
    path = _config_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    cached = _WHITELIST_CACHE.get(_WHITELIST_KEY)
    if cached is not None and cached[0] == mtime:
        return dict(cached[1])

    configured: dict[str, list[str]] = {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        for name, aliases in (raw.get("tenant_tenants") or {}).items():
            key = str(name).strip()
            if key:
                configured[key] = [str(a).strip() for a in (aliases or []) if str(a).strip()]
    except Exception:                                        # noqa: BLE001
        configured = {}

    if not configured:
        configured = {k: list(v) for k, v in DEFAULT_TENANTS.items()}
    _WHITELIST_CACHE.set(_WHITELIST_KEY, (mtime, configured))
    return dict(configured)


# 兜底白名单：team-ai 的 exe-business-docs 目录名抽取 + 人工确认。
# 为什么要写进代码：公司容器里 /app/config.json 是 Secret 只读挂载、subPath 挂载
# 也不热更新，改名单要改 K8s 资源 + 重启。内置一份完整名单，部署即生效，
# 运维零操作；名单变化时改这里发版即可（临时调整仍可用 OV_TENANT_TENANTS 覆盖）。
DEFAULT_TENANTS: dict[str, list[str]] = {
    "万和": ["vanward"],
    "中国双汇": ["zgsh"],
    "乐高": ["lego"],
    "九号": ["ninebot"],
    "兜课堂": ["dkt"],
    "周六福": ["zlf"],
    "喜茶": ["heytea"],
    "宝胜": ["ps"],
    "建发股份": ["chinacnd"],
    "快乐蜂": ["jfcchina"],
    "新城悦": ["xcyfw"],
    "日邮": ["ylcn"],
    "星创视界": ["novavision"],
    "星巴克": ["starbucks"],
    "森马": ["semir"],
    "波司登": ["bsd"],
    "海天调味": ["haday"],
    "潘多拉": ["pandora"],
    "火星人": ["marssenger"],
    "瑞表": ["swatch"],
    "福耀": ["fuyao"],
    "粒上皇": ["lsh"],
    "薛记": ["xueji"],
    "西顿": ["cdn"],
    "雅迪": ["yadea"],
}

HTTP_BAD_REQUEST = 400

_STORE: TenantMemoryStore | None = None
_SCHEDULER: TenantScheduler | None = None


def _store() -> TenantMemoryStore:
    """批次账本（PostgreSQL）。懒加载单例，跟控制台同生命周期。"""
    global _STORE
    if _STORE is None:
        _STORE = TenantMemoryStore()
    return _STORE


def _param(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name) or []
    return values[0].strip() if values else ""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _require(value: str, name: str) -> str:
    if not value:
        raise OVError(HTTP_BAD_REQUEST, f"缺少参数 {name}")
    return value


def _children(client: OVClient, key: str, uri: str) -> list[dict[str, Any]]:
    """列目录下的一层（不存在时返回空）。"""
    try:
        nodes = client.list_tree(key, uri)
    except OVError as exc:
        if exc.status in (404, 403):
            return []
        raise
    return [node for node in nodes if isinstance(node, dict)]


def _rel(node: dict[str, Any]) -> str:
    return str(node.get("rel_path") or node.get("name") or "").strip("/")


def init_tenant_scheduler(client: OVClient) -> TenantScheduler:
    """控制台启动时调用：建调度器并起后台线程（跑不跑看 enabled）。"""
    global _SCHEDULER
    if _SCHEDULER is None:
        config = client.config
        _SCHEDULER = TenantScheduler(
            client, _store(), _tenants,
            interval_seconds=int(float(getattr(config, "tenant_memory_interval_hours", 24)) * 3600),
            enabled=bool(getattr(config, "tenant_memory_enabled", False)),
        )
        _SCHEDULER.start()
    return _SCHEDULER


def _scheduler(client: OVClient) -> TenantScheduler:
    return init_tenant_scheduler(client)


def route_tenant_schedule(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """定时归集的开关。

    GET  看状态；POST {enabled, interval_hours} 开关并落盘。
    """
    scheduler = _scheduler(client)
    if body is None:
        return scheduler.status()

    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        enabled = str(enabled).lower() in ("true", "1", "yes", "on")
    raw_hours = body.get("interval_hours")
    hours: float | None = None
    if raw_hours is not None:
        try:
            hours = float(raw_hours)
        except (TypeError, ValueError):
            raise OVError(HTTP_BAD_REQUEST, "interval_hours 必须是数字") from None
        if hours <= 0:
            raise OVError(HTTP_BAD_REQUEST, "interval_hours 必须大于 0")

    status = scheduler.set_enabled(enabled, interval_hours=hours)
    _persist_schedule(client, enabled, status["interval_hours"])
    return status


def _persist_schedule(client: OVClient, enabled: bool, interval_hours: float) -> None:
    """把开关写回 config.json，控制台重启后状态还在。

    写不进去不影响本次生效，只是重启后会退回默认（关闭）。
    """
    import json as _json
    from src.paths import ROOT

    path = ROOT / "config.json"
    try:
        raw = _json.loads(path.read_text(encoding="utf-8"))
        raw["tenant_memory_enabled"] = bool(enabled)
        raw["tenant_memory_interval_hours"] = float(interval_hours)
        path.write_text(_json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:                                        # noqa: BLE001
        pass


def route_tenant_schedule_run(client: OVClient, query: dict[str, list[str]],
                              body: dict[str, Any] | None) -> dict[str, Any]:
    """立刻跑一轮（不等定时）。开关关着也能跑，方便先手动试一次。"""
    return _scheduler(client).run_once()


def route_tenant_list(client: OVClient, query: dict[str, list[str]],
                      body: dict[str, Any] | None) -> dict[str, Any]:
    """租户总览：每个租户有多少条记忆、谁贡献的、最后更新。"""
    key, _ = client.admin_key()
    nodes = _children(client, key, COLLECT_ROOT)

    tenants: list[dict[str, Any]] = []
    for node in nodes:
        if not node.get("isDir"):
            continue
        name = _rel(node)
        # list_tree 是递归的：深层节点会带斜杠（如 "星巴克/memory"），只认顶层
        if not name or "/" in name or name.startswith("_"):
            continue  # _unassigned 等系统目录不算租户
        files = [n for n in _children(client, key, f"{COLLECT_ROOT}/{name}/{MEMORY_SUBDIR}")
                 if not n.get("isDir")]
        owners: dict[str, int] = {}
        latest = ""
        for item in files:
            uri = f"{COLLECT_ROOT}/{name}/{MEMORY_SUBDIR}/{_rel(item)}"
            try:
                meta = parse_header(client.read_uri(key, uri))
            except OVError:
                meta = {}
            owner = meta.get("owner") or "?"
            owners[owner] = owners.get(owner, 0) + 1
            stamp = str(item.get("modTime") or "")
            latest = max(latest, stamp)
        # 0 条的租户不列：撤销干净后目录可能还留着，
        # 但界面上显示"这个客户 0 条记忆"只会造成误解。
        if not files:
            continue
        tenants.append({
            "name": name,
            "count": len(files),
            "owners": [{"user": u, "count": c}
                       for u, c in sorted(owners.items(), key=lambda kv: -kv[1])],
            "updated_at": latest,
            "aliases": list(_tenants(client).get(name, [])),
        })

    tenants.sort(key=lambda item: -item["count"])
    return {
        "base": COLLECT_ROOT,
        "tenants": tenants,
        "total": sum(item["count"] for item in tenants),
        "whitelist": sorted(_tenants(client)),
        "collected_at": _now(),
    }


def route_tenant_detail(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """某个租户下的全部记忆（带归属信息）。"""
    tenant = _require(_param(query, "tenant"), "tenant")
    key, _ = client.admin_key()
    prefix = f"{COLLECT_ROOT}/{tenant}/{MEMORY_SUBDIR}"
    nodes = _children(client, key, prefix)

    items: list[dict[str, Any]] = []
    for node in nodes:
        if node.get("isDir"):
            continue
        name = _rel(node)
        if "/" in name:
            continue  # 只认 memory/ 下的直接文件
        uri = f"{prefix}/{name}"
        try:
            meta = parse_header(client.read_uri(key, uri))
        except OVError:
            meta = {}
        items.append({
            "name": name,
            "uri": uri,
            "title": name.replace(".md", "").split("-", 1)[-1],
            "owner": meta.get("owner", ""),
            "source": meta.get("source", ""),
            "category": meta.get("category", ""),
            "matched_alias": meta.get("matched_alias", ""),
            "matched_in": meta.get("matched_in", "title"),
            "collected_at": meta.get("collected_at", ""),
            "size": int(node.get("size") or 0),
        })
    items.sort(key=lambda item: item.get("collected_at", ""), reverse=True)

    index_text = ""
    try:
        index_text = client.read_uri(key, f"{COLLECT_ROOT}/{tenant}/{TENANT_FILE}")
    except OVError:
        pass

    return {
        "tenant": tenant,
        "aliases": list(_tenants(client).get(tenant, [])),
        "items": items,
        "count": len(items),
        "index": index_text,
    }


def _require_tenant_write_enabled() -> None:
    """租户写入开关：v2 已切到 resources/projects/，`resources/tenants/` 已删除。

    这两条写入路径（归集 / 提炼）都会在 `resources/tenants/` 下建目录。
    开关关着时直接拒绝，避免界面上误点一下把刚删掉的目录又建回来。
    """
    try:
        raw = json.loads(_config_path().read_text(encoding="utf-8"))
    except Exception:                                        # noqa: BLE001
        raw = {}
    if raw.get("tenant_memory_enabled", False):
        return
    raise OVError(
        409,
        "租户归集已停用：记忆分类已切到 v2（项目为主角），落点为 "
        "viking://resources/projects/，旧的 resources/tenants/ 已删除。"
        "如需恢复旧流程，把 config.json 的 tenant_memory_enabled 设为 true。",
    )


def route_tenant_collect(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """触发一次归集。默认 dry-run，只有显式传 dry_run=false 才真正写入。"""
    payload = body or {}
    user = _require(str(payload.get("user") or "").strip(), "user")
    dry_run = payload.get("dry_run", True)
    if not isinstance(dry_run, bool):
        dry_run = str(dry_run).lower() not in ("false", "0", "no")
    limit = int(payload.get("limit") or 0)
    if not dry_run:
        _require_tenant_write_enabled()

    return run_collect(client, user, compile_tenants(_tenants(client)), _store(),
                       limit=limit, dry_run=dry_run)


def route_tenant_content(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """读某个租户空间下的文件内容（索引或副本）。"""
    uri = _require(_param(query, "uri"), "uri")
    if not uri.startswith(COLLECT_ROOT):
        raise OVError(HTTP_BAD_REQUEST, f"只允许读取 {COLLECT_ROOT} 下的内容")
    key, _ = client.admin_key()
    return {"uri": uri, "content": client.read_uri(key, uri, raw=True)}


def route_tenant_batches(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """归集批次列表。界面上「撤销」就是对着这些批次点的。"""
    limit = int(_param(query, "limit") or 20)
    batches = _store().list_batches(limit=limit)
    for item in batches:
        # done 且真的复制过才可撤（复制 0 条的批次没有可删的东西）；
        # partial=上次没删干净，无论复制几条都允许再撤一次
        stats = item.get("stats") or {}
        item["can_rollback"] = (
            (item.get("status") == "done" and bool(stats.get("copied")))
            or item.get("status") == "partial"
        )
        item["rolling_back"] = item.get("status") == "rolling_back"
    return {"batches": batches}


def route_tenant_rollback(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """撤销一个批次：删掉它复制出去的副本，并按实际目录重建索引。"""
    payload = body or {}
    raw = payload.get("batch_id")
    try:
        batch_id = int(raw)
    except (TypeError, ValueError):
        raise OVError(HTTP_BAD_REQUEST, "缺少 batch_id") from None
    index = compile_tenants(_tenants(client))
    return start_rollback(client, _store(), batch_id, index)


def route_tenant_reindex(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """手动重建租户索引。

    自动重建是延迟跑的（刚写完副本时 OV 还在建索引，抢不到锁）。
    这里给一个手动入口：发现 _tenant.md 条数对不上时点一下。
    body: {tenants: [...]}，省略则重建全部已知租户。
    """
    payload = body or {}
    wanted = payload.get("tenants")
    if not isinstance(wanted, list) or not wanted:
        wanted = sorted(_tenants(client))
    return _scheduler(client).rebuild_indexes([str(t) for t in wanted])


def route_tenant_whitelist(client: OVClient, query: dict[str, list[str]],
                           body: dict[str, Any] | None) -> dict[str, Any]:
    """租户白名单的读与整体保存。

    GET  返回 {tenants: {中文名: [别名...]}}
    POST body {tenants: {...}} 整体替换并落盘

    为什么整体替换而不是增量：界面上是"编辑一张表"，增量接口容易和前端状态对不上，
    整体替换语义最直白，前端改完一次性提交即可。
    """
    if body is None:
        return {"tenants": _tenants(client)}

    incoming = body.get("tenants")
    if not isinstance(incoming, dict):
        raise OVError(HTTP_BAD_REQUEST, "tenants 必须是对象：{中文名: [别名...]}")

    cleaned: dict[str, list[str]] = {}
    for name, aliases in incoming.items():
        key = str(name).strip()
        if not key:
            continue
        if not isinstance(aliases, list):
            raise OVError(HTTP_BAD_REQUEST, f"{key} 的别名必须是数组")
        values = [str(a).strip() for a in aliases if str(a).strip()]
        # 去重但保持顺序
        seen: set[str] = set()
        cleaned[key] = [a for a in values if not (a.lower() in seen or seen.add(a.lower()))]

    if not cleaned:
        raise OVError(HTTP_BAD_REQUEST, "至少保留一个租户")

    path = _config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                        # noqa: BLE001
        raw = {}
    raw["tenant_tenants"] = cleaned
    try:
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    except OSError as exc:
        # 容器里 /app/config.json 是 Secret 只读挂载：写不进去，但要让运维知道
        # 下一步该干什么，而不是抛一个裸的 Read-only file system。
        raise OVError(HTTP_BAD_REQUEST, (
            f"配置文件只读，无法保存租户白名单（{path} 由 Secret 挂载）。"
            f"请改用环境变量 {TENANTS_ENV}（JSON 字符串）注入，"
            "或更新 Secret 里的 config.json 后重启。"
        )) from exc

    _WHITELIST_CACHE.discard(_WHITELIST_KEY)                 # 下次读会重新加载

    return {"tenants": cleaned, "saved": True}


def route_tenant_projects(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """列出某个租户下已提炼出的项目记忆卡。"""
    tenant = _require(_param(query, "tenant"), "tenant")
    key, _ = client.admin_key()
    prefix = tenant_uri(tenant, PROJECTS_SUBDIR)
    nodes = _children(client, key, prefix)

    projects: list[dict[str, Any]] = []
    for node in nodes:
        if not node.get("isDir"):
            continue
        name = _rel(node)
        if "/" in name:
            continue                       # 只认 projects/<项目>/ 这一层
        uri = f"{prefix}/{name}/README.md"
        try:
            text = client.read_uri(key, uri)
        except OVError:
            continue
        summary = ""
        in_summary = False
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("## 这条工作线在做什么"):
                in_summary = True
                continue
            if in_summary:
                if stripped.startswith("## "):
                    break
                if stripped:
                    summary = stripped
                    break
        projects.append({"name": name, "uri": uri, "summary": summary,
                         "size": len(text)})

    projects.sort(key=lambda item: item["name"])
    return {"tenant": tenant, "projects": projects, "count": len(projects)}


def route_tenant_distill(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """从租户记忆提炼项目记忆卡。

    body: {tenant, dry_run}。dry_run 默认 true——提炼要调好几次模型，
    先看结果再决定要不要写。
    """
    payload = body or {}
    tenant = _require(str(payload.get("tenant") or "").strip(), "tenant")
    dry_run = payload.get("dry_run", True)
    if not isinstance(dry_run, bool):
        dry_run = str(dry_run).lower() not in ("false", "0", "no")
    if not dry_run:
        _require_tenant_write_enabled()
    return distill_tenant(client, tenant, dry_run=dry_run)
