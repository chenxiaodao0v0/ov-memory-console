"""案例知识包：选案例 → 读它关联的经验 → 生成自包含文档 → 发到选定空间。

为什么不用 compile：它的 memory 模式只能处理**单个目录**
（`to` 是一个 URI，`memory_type` 从它推出），提示词还明确写着
`Do not merge different types`，隔离处理器硬编码 "There is no cross-space mixing"。
所以它只能做同分类内的去重，做不到「把案例和它挂的经验组织成一份可分享文档」。

这里的产出是**完全自包含**的：不引用任何私有目录下的原文，因此别人打开就能读，
也不会因为原作者删了原文而失效。

模型配置复用 OpenViking 自己的 `ov.conf`（同一个端点），不再引入一套密钥。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from src.core.ovclient import OVClient, OVError

# 单篇正文截断：防止个别长文档吃掉预算
PER_DOC_CHAR_CAP = 6000
# 单次送给模型的总材料上限（约 40k token）
MATERIAL_CHAR_CAP = 120_000
# 读正文并发数
FETCH_WORKERS = 8
# 案例清单缓存：list_memories 拉 500+ 条要 400~500ms，是打开页面最慢的一段
INVENTORY_TTL_SECONDS = 60
# 单篇元信息（Task Signature / 关联经验数）缓存：按 (uri, mod_time) 失效
META_TTL_SECONDS = 300
META_CACHE_MAX = 3000

_INVENTORY_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_META_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


def _cache_get(store: dict, key: Any, ttl: float) -> Any | None:
    with _CACHE_LOCK:
        hit = store.get(key)
        if not hit:
            return None
        expires, value = hit
        if time.time() > expires:
            store.pop(key, None)
            return None
        return value


def _cache_put(store: dict, key: Any, value: Any, ttl: float,
               limit: int | None = None) -> None:
    with _CACHE_LOCK:
        if limit is not None and len(store) >= limit:
            now = time.time()
            for stale in [k for k, (exp, _) in store.items() if exp < now][:max(1, limit // 4)]:
                store.pop(stale, None)
            while len(store) >= limit:          # 仍满就按插入顺序丢最早的
                store.pop(next(iter(store)), None)
        store[key] = (time.time() + ttl, value)


def _case_inventory(client: OVClient, user: str, *,
                    refresh: bool = False) -> list[dict[str, Any]]:
    """该用户的案例清单（只含 .md），默认缓存 60 秒。

    list_memories 一次拉回几百条，是打开页面最慢的一步；新提炼的案例最多晚 1 分钟
    出现，点「刷新」可以强制穿透缓存。
    """
    if not refresh:
        cached = _cache_get(_INVENTORY_CACHE, user, INVENTORY_TTL_SECONDS)
        if cached is not None:
            return cached
    items = [i for i in client.list_memories(user, "cases")
             if str(i.get("uri") or "").endswith(".md")]
    _cache_put(_INVENTORY_CACHE, user, items, INVENTORY_TTL_SECONDS)
    return items

SYSTEM_PROMPT = """你在为团队整理一份可分享的案例文档。材料包含一个案例（问题场景、验收标准）
和它关联的经验（具体做法、踩过的坑）。

要求：
1. 只使用材料里出现的事实，不要编造、不要补充常识。材料没写的不要写。
2. 以「这个案例解决了什么问题」为主线组织，而不是把经验原文拼起来。
3. 保留经验里的具体数字、命令、判断条件——这些是读者最需要的。
4. 案例的 Task Signature 用来说明适用场景。
5. 如果经验之间有矛盾，保留双方并标注各自的适用前提，不要二选一。
6. 输出 Markdown，标题层级从 ## 起（不要用一级标题）。

推荐结构（按材料实际内容取舍，不要为了凑结构而编内容）：
## 适用场景
## 核心做法
## 关键判断依据
## 常见坑与规避
## 验收标准

重要：这份文档会被同事用自然语言检索。`## 适用场景` 的第一段必须写成
「一线同事描述这个问题时会怎么说」，而不是抽象的概括。具体要求：
1. 直接写出问题现象和痛点用词，例如「面板难懂」「要手动同步权限」
   「配置项看不懂」「每次都得手动跑一遍」，这些词要原样出现在正文里。
2. 保留案例 Task Signature 里的具体描述（角色、操作、对象），不要抽象成
   「完成某功能改造」这种说了等于没说的表述。
3. 如果材料里出现了同义词（如「人话化」「预设化」「简化」），一并写进正文，
   让不同的搜索习惯都能命中。
4. 标题里的核心词也要在 `## 适用场景` 里出现一次，避免只在文件名里出现。
"""

TITLE_PROMPT = """给下面这份文档起一个标题。要求：
- 不超过 20 个汉字
- 说清「解决什么问题」，不要用「某某方案」「某某总结」「浅谈」这类空泛词
- 只输出标题本身，不要引号、不要标点结尾、不要解释

文档内容：
{body}"""


# ---------- 模型端点 ----------

def _vlm_from_file(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("vlm") or {}
    except Exception:
        return {}


# 模型端点的环境变量名。容器部署（公司环境）没有 ov.conf，只能靠环境变量注入密钥，
# 变量值由平台 Secret 提供，绝不写进仓库文件。
VLM_ENV_KEYS = {
    "api_base": ("OV_VLM_API_BASE", "VLM_API_BASE"),
    "api_key": ("OV_VLM_API_KEY", "VLM_API_KEY"),
    "model": ("OV_VLM_MODEL", "VLM_MODEL"),
}


def _vlm_from_env() -> dict[str, Any]:
    """从环境变量取模型配置。"""
    out: dict[str, Any] = {}
    for field, names in VLM_ENV_KEYS.items():
        for name in names:
            value = os.environ.get(name)
            if value and value.strip():
                out[field] = value.strip()
                break
    return out


def _vlm_from_console_config() -> dict[str, Any]:
    """从控制台配置文件的 `vlm` 段取（本地开发用，公司环境走环境变量）。"""
    try:
        from src.paths import ROOT

        raw = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    except Exception:                                        # noqa: BLE001
        return {}
    section = raw.get("vlm")
    return dict(section) if isinstance(section, dict) else {}


def vlm_settings() -> dict[str, Any]:
    """取模型端点配置。

    优先级：环境变量 > 控制台配置 `vlm` 段 > 本地 ov.conf > 容器内 ov.conf。
    容器部署只能用前两者 —— 公司镜像里没有 `~/.openviking/ov.conf`，
    也没有可 `docker exec` 的对端，所以**必须**通过环境变量注入。
    """
    overrides = {**_vlm_from_console_config(), **_vlm_from_env()}
    if overrides.get("api_key") and overrides.get("api_base"):
        return overrides
    for path in (Path("ov.conf"),
                 Path.home() / ".openviking" / "ov.conf",
                 Path(r"C:\Users\jiashuai.chen\.openviking\ov.conf")):
        if path.exists():
            cfg = _vlm_from_file(path)
            if cfg.get("api_key"):
                return {**cfg, **overrides}
    # 本地 Docker 部署时容器里必有
    import subprocess
    try:
        out = subprocess.run(
            ["docker", "exec", "openviking", "cat", "/app/.openviking/ov.conf"],
            capture_output=True, text=True, timeout=20)
        if out.returncode == 0 and out.stdout.strip():
            return json.loads(out.stdout).get("vlm") or {}
    except Exception:
        pass
    return overrides


def _chat(messages: list[dict[str, str]], settings: dict[str, Any],
          timeout: int = 300) -> str:
    base = str(settings.get("api_base") or "").rstrip("/")
    key = str(settings.get("api_key") or "")
    model = str(settings.get("model") or "")
    if not (base and key and model):
        raise OVError(500, "缺少模型配置（api_base / api_key / model），无法提炼案例文档")
    body = json.dumps({"model": model, "messages": messages,
                       "temperature": 0.2, "stream": False}).encode()
    req = urllib.request.Request(
        f"{base}/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"}, method="POST")
    try:
        raw = urllib.request.urlopen(req, timeout=timeout).read()
    except urllib.error.HTTPError as exc:
        raise OVError(502, f"模型调用失败 HTTP {exc.code}: "
                           f"{exc.read().decode(errors='replace')[:200]}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise OVError(504, f"模型调用超时或不可达: {exc}") from exc
    choices = (json.loads(raw).get("choices") or [])
    if not choices:
        raise OVError(502, "模型返回空结果")
    return str((choices[0].get("message") or {}).get("content") or "")


# ---------- 读取与解析 ----------

def _strip_fields(text: str) -> str:
    """去掉 front-matter 与结构化字段块，只留正文。"""
    body = re.sub(r"<!-- MEMORY_FIELDS.*?-->", "", text, flags=re.S)
    body = re.sub(r"\A---\n.*?\n---\n", "", body, flags=re.S)
    return body.strip()


def _clip(text: str) -> str:
    return text if len(text) <= PER_DOC_CHAR_CAP else \
        text[:PER_DOC_CHAR_CAP] + "\n…（原文较长，此处截断）"


def _section(text: str, name: str) -> str:
    """取某个 ## 小节的正文（到下一个 ## 为止）。"""
    m = re.search(rf"^##\s+{re.escape(name)}\s*$(.*?)(?=^##\s|\Z)",
                  text, re.S | re.M)
    return m.group(1).strip() if m else ""


def _linked_experiences(case_uri: str, case_body: str) -> list[str]:
    """解析 `## Linked Experiences` 里的相对链接，换算成 experiences 的 URI。"""
    base = case_uri.rsplit("/", 1)[0]
    uris: list[str] = []
    for raw in re.findall(r"\]\(([^)]+\.md)\)", case_body):
        target = raw
        parent = base
        # 每个 ../ 只上跳一级：../experiences/x.md 从 cases 跳到 memories 再拼
        while target.startswith("../"):
            target = target[3:]
            parent = parent.rsplit("/", 1)[0]
        uri = f"{parent}/{target.lstrip('/')}"
        if uri not in uris:
            uris.append(uri)
    return uris


def _experience_index(client: OVClient, user: str) -> dict[str, str]:
    """经验文件名 → URI。案例正文里的相对链接可能和真实文件名差前缀
    （如链接写 `xx.md`、真实文件叫 `TeamRD-xx.md`），用它兜底。"""
    index: dict[str, str] = {}
    try:
        items = client.list_memories(user, "experiences")
    except OVError:
        return index
    for item in items:
        uri = str(item.get("uri") or "")
        name = uri.rsplit("/", 1)[-1]
        if name.endswith(".md"):
            index[name[:-3]] = uri
    return index


def _resolve_experience(candidate: str, index: dict[str, str]) -> str:
    """把链接换算的 URI 校正到真实文件：先精确名，再按前缀后缀兜底。"""
    name = candidate.rsplit("/", 1)[-1]
    if not name.endswith(".md"):
        return candidate
    stem = name[:-3]
    if stem in index:
        return index[stem]
    for key, uri in index.items():
        if key.endswith("-" + stem) or key.endswith("_" + stem):
            return uri
    return candidate


def _mod_time(item: dict[str, Any]) -> str:
    """记忆条目的修改时间：list_memories 用 mod_time，list_tree 用 modTime。"""
    return str(item.get("mod_time") or item.get("mtime") or item.get("modTime") or "")


def list_cases(client: OVClient, user: str, *, query: str = "",
               page: int = 1, size: int = 10,
               refresh: bool = False) -> dict[str, Any]:
    """列出案例（服务端分页）。

    只读当前页那几篇的正文来取 Task Signature 与关联数量——
    之前是全量读 277 篇，实测 55 秒；现在一页 10 篇约 3 秒。
    关键词过滤按 uri 做，不读正文。
    """
    key = client.user_key(user)
    items = _case_inventory(client, user, refresh=refresh)
    keyword = query.strip().lower()
    if keyword:
        items = [i for i in items
                 if keyword in str(i.get("uri") or "").split("/")[-1].lower()]
    # 默认最近的排前面：531 个案例按文件名排序等于随机，找刚提炼的那篇要翻几十页。
    # 注意 list_memories 返回的字段是 mod_time（下划线），不是 mtime/modTime。
    items.sort(key=lambda i: (str(_mod_time(i)), str(i.get("uri") or "")), reverse=True)

    total = len(items)
    page = max(1, page)
    size = max(5, min(100, size))
    start = (page - 1) * size
    # 只读这一页，不碰其它页
    window = items[start:start + size]

    def inspect(item: dict[str, Any]) -> dict[str, Any] | None:
        uri = str(item.get("uri") or "")
        stamp = _mod_time(item)
        cache_key = (uri, stamp)
        if not refresh:                      # 「刷新」要连正文元信息一起重读
            cached = _cache_get(_META_CACHE, cache_key, META_TTL_SECONDS)
            if cached is not None:
                return {**cached, "mtime": stamp}
        try:
            body = _strip_fields(client.read_uri(key, uri, raw=True))
        except OVError:
            return None
        sig = _section(body, "Task Signature").splitlines()
        meta = {"uri": uri, "name": uri.split("/")[-1][:-3],
                "signature": (sig[0].strip() if sig else "")[:120],
                "linked_count": len(_linked_experiences(uri, body))}
        _cache_put(_META_CACHE, cache_key, meta, META_TTL_SECONDS, META_CACHE_MAX)
        return {**meta, "mtime": stamp}

    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        rows = [r for r in pool.map(inspect, window) if r]
    return {"total": total, "page": page, "size": size,
            "pages": max(1, (total + size - 1) // size), "cases": rows}


def _collect_case(client: OVClient, user: str, case_uri: str
                  ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """读**一个**案例和它关联的经验。返回 (materials, missing)。"""
    key = client.user_key(user)
    materials: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    try:
        body = _strip_fields(client.read_uri(key, case_uri, raw=True))
    except OVError:
        return [], [{"uri": case_uri, "reason": "案例已不存在"}]
    materials.append({"type": "case", "uri": case_uri,
                      "name": case_uri.split("/")[-1][:-3], "body": _clip(body)})

    # 案例里的相对链接常常丢前缀（`TeamRD-`），先用真实经验清单建索引
    experience_index = _experience_index(client, user)
    wanted: list[str] = []
    for exp in _linked_experiences(case_uri, body):
        exp = _resolve_experience(exp, experience_index)
        if exp not in wanted:
            wanted.append(exp)

    def fetch(uri: str) -> tuple[str, dict[str, Any] | None]:
        try:
            exp_body = _strip_fields(client.read_uri(key, uri, raw=True))
        except OVError:
            return uri, None
        return uri, {"type": "experience", "uri": uri,
                     "name": uri.split("/")[-1][:-3], "body": _clip(exp_body)}

    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        for uri, got in pool.map(fetch, wanted):
            if got is None:
                missing.append({"uri": uri, "reason": "关联的经验已不存在"})
            else:
                materials.append(got)
    return materials, missing


def _render_material(materials: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    cases = [m for m in materials if m["type"] == "case"]
    exps = [m for m in materials if m["type"] == "experience"]
    if cases:
        parts.append("# 案例\n")
        for m in cases:
            parts.append(f"\n## {m['name']}\n{m['body']}\n")
    if exps:
        parts.append("\n# 关联经验\n")
        for m in exps:
            parts.append(f"\n## {m['name']}\n{m['body']}\n")
    return "".join(parts)


def case_detail(client: OVClient, user: str, case_uri: str) -> dict[str, Any]:
    """单个案例的详情（抽屉里展示）：正文 + 关联经验名。"""
    if not case_uri:
        raise OVError(400, "请选择一个案例")
    key = client.user_key(user)
    body = _strip_fields(client.read_uri(key, case_uri, raw=True))
    sig = _section(body, "Task Signature").splitlines()
    index = _experience_index(client, user)
    linked = []
    for exp in _linked_experiences(case_uri, body):
        resolved = _resolve_experience(exp, index)
        linked.append(resolved.rsplit("/", 1)[-1][:-3])
    return {
        "uri": case_uri,
        "name": case_uri.rsplit("/", 1)[-1][:-3],
        "signature": (sig[0].strip() if sig else "")[:200],
        "content": body,
        "chars": len(body),
        "linked": linked,
    }


def compose(client: OVClient, user: str, *, case_uri: str,
            instruction: str = "") -> dict[str, Any]:
    """提炼案例文档（单个案例，不落盘）。"""
    if not case_uri:
        raise OVError(400, "请选择一个案例")
    settings = vlm_settings()
    materials, missing = _collect_case(client, user, case_uri)
    if not materials:
        raise OVError(400, "案例读不到内容")
    material = _render_material(materials)
    truncated = len(material) > MATERIAL_CHAR_CAP
    if truncated:
        material = material[:MATERIAL_CHAR_CAP]

    user_msg = material
    if instruction.strip():
        user_msg = f"{user_msg}\n\n---\n\n额外要求：{instruction.strip()}"

    body = _chat([{"role": "system", "content": SYSTEM_PROMPT},
                  {"role": "user", "content": user_msg}], settings)
    body = _strip_fence(body).strip()
    if not body:
        raise OVError(502, "模型返回空内容")

    title = _make_title(body, settings)
    # 作者标注：材料在用户私有目录，别人无权重看原文，所以只标作者不标来源
    header = f"> 整理者：{user} ｜ {time.strftime('%Y-%m-%d')}\n\n"
    return {"title": title, "content": header + body,
            "author": user, "chars": len(body),
            "materials": {
                "cases": [m["name"] for m in materials if m["type"] == "case"],
                "experiences": [m["name"] for m in materials if m["type"] == "experience"],
            },
            "missing": missing, "truncated": truncated,
            "case_uri": case_uri, "case": materials[0]["name"]}


def _make_title(body: str, settings: dict[str, Any]) -> str:
    """让模型起标题；失败就退回正文首个 ## 小节名，不让整批失败。"""
    try:
        raw = _chat([{"role": "user",
                      "content": TITLE_PROMPT.format(body=body[:1500])}],
                    settings, timeout=90)
    except OVError:
        raw = ""
    title = raw.strip().strip("《》\"'`#*").splitlines()[0].strip() if raw.strip() else ""
    if title:
        return title[:40]
    m = re.search(r"^##\s+(.+)$", body, re.M)
    return (m.group(1).strip()[:40] if m else "案例分享")


def _strip_fence(text: str) -> str:
    m = re.match(r"\A```(?:markdown|md)?\n(.*?)\n```\s*\Z", text, re.S)
    return m.group(1) if m else text
