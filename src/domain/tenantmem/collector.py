"""租户记忆归集 · 执行器（一期）

把命中租户白名单的个人记忆，复制到租户共享空间，让团队按客户翻得到。

三条设计约束：
  1. **只复制不删除** —— 源记忆永远留在个人空间，归集错了撤销也伤不到源
  2. **幂等** —— 用正文 sha256 比对，重扫不会产生重复副本
  3. **归属头必带** —— 每条副本写清 owner / source / matched_alias，
     否则团队空间会退化成无主知识池

所有写入都走同一个 admin key（租户空间属于团队，不属于某个成员）。
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from typing import Any

from src.core.ovclient import OVClient, OVError

COLLECT_ROOT = "viking://resources/tenants"
TENANT_FILE = "_tenant.md"
MEMORY_SUBDIR = "memory"
MEMORY_SECTION = "## 记忆"

# 一期保守策略：命中就**不复制正文**，只在索引留标题 + 原文链接。
# 不做打码——打码漏一个字段就等于没打。
SENSITIVE_WORDS = (
    "sk-", "ovgw_", "password", "passwd", "secret",
    "token", "192.168.", "10.",
)

# 文件名里不能出现的字符
_FILENAME_BAD = re.compile(r"[\\/:*?\"<>|\s]+")

# OV 写完文件后语义处理还没结束时会返回 409（resource is busy），
# 同一路径连续写必然撞上。实测间隔几百毫秒即可恢复。
# 写入重试间隔。OV 写完要重建语义索引，同一文件连续写会撞 409，
# 而索引耗时可达数秒，所以重试窗口要拉到十几秒，不能只试两秒就放弃。
# OV 写完文件后异步建索引期间，同一路径会 409「resource is busy」。
# 实测刚写完项目卡再改项目，锁能持续 ~13 秒；原预算 15 秒太贴边，
# 放大到 ~43 秒，避免「提炼完里程碑紧接着编辑项目」必失败。
WRITE_RETRY_DELAYS = (1.0, 2.0, 4.0, 8.0, 12.0, 16.0)

# 记忆正文里的敏感值被替换成 {{ov_privacy:<user>:viking://...#/values/xxx}} 占位符，
# 其中含 session UUID 与隐私路径。这对团队共享没有意义，还会泄漏内部结构，
# 所以标题与文件名里一律清掉，只留一个可读的「已脱敏」标记。
_PRIVACY_PLACEHOLDER = re.compile(r"\{\{ov_privacy:[^}]*\}\}")
MASK_TOKEN = "已脱敏"

# _tenant.md 的记忆行格式，用于重写时保留历史条目
_MEMORY_LINE = re.compile(r"^-\s+\*\*(?P<date>[^*]+)\*\*\s+·\s+\[(?P<title>[^\]]+)\]\((?P<link>[^)]+)\)\s+·\s+by\s+(?P<owner>.+)$")


@dataclass
class EntryResult:
    """一条记忆的归集结果。"""

    uri: str
    user_id: str
    tenant: str = ""
    action: str = ""            # copied | indexed | skipped | unmasked | suspect | error
    target: str = ""
    matched_alias: str = ""
    matched_in: str = "title"   # title=文件名强匹配；text=正文弱匹配
    content_hash: str = ""
    title: str = ""
    error: str = ""
    rule_id: str = ""           # 规则归集时带上，规则卡片按它聚合
    space_uri: str = ""         # 落点空间目录（规则产物目录）


@dataclass
class UserStats:
    """一个用户的批次统计。"""

    user_id: str
    scanned: int = 0
    matched: int = 0
    copied: int = 0
    indexed: int = 0
    skipped: int = 0
    suspect: int = 0
    failed: int = 0
    text_candidates: int = 0    # 正文 grep 找到的候选数
    text_matched: int = 0       # 其中真正归集的（弱匹配）
    results: list[EntryResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id, "scanned": self.scanned,
            "matched": self.matched, "copied": self.copied,
            "indexed": self.indexed, "skipped": self.skipped,
            "suspect": self.suspect, "failed": self.failed,
            "text_candidates": self.text_candidates,
            "text_matched": self.text_matched,
        }


def sanitize_title(title: str) -> str:
    """去掉标题里的隐私占位符。"""
    text = _PRIVACY_PLACEHOLDER.sub(MASK_TOKEN, title or "")
    return re.sub(r"\s+", " ", text).strip()


def slug(title: str, limit: int = 60) -> str:
    """标题转文件名。

    保留中文（团队要能一眼看懂），只去掉路径分隔符与空白；
    超长截断，避免文件系统报错。
    """
    text = _FILENAME_BAD.sub("-", sanitize_title(title or "")).strip("-")
    return text[:limit] or "untitled"


def tenant_uri(tenant: str, *parts: str) -> str:
    """拼租户空间下的 URI。"""
    pieces = [COLLECT_ROOT, tenant, *parts]
    return "/".join(piece.strip("/") for piece in pieces if piece)


def now_stamp() -> str:
    """本地时区的 ISO 时间戳，精确到秒。"""
    from datetime import datetime

    return datetime.now().astimezone().isoformat(timespec="seconds")


def content_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def contains_sensitive(text: str) -> bool:
    lowered = (text or "").lower()
    return any(word in lowered for word in SENSITIVE_WORDS)


def build_header(*, owner: str, source: str, category: str, tenant: str,
                 matched_alias: str, collected_at: str, digest: str,
                 matched_in: str = "title") -> str:
    """副本的归属头。字段顺序固定，便于解析与人工浏览。"""
    return (
        "<!-- memory-meta\n"
        f"owner: {owner}\n"
        f"source: {source}\n"
        f"category: {category}\n"
        f"tenant: {tenant}\n"
        f"matched_alias: {matched_alias}\n"
        f"matched_in: {matched_in}\n"
        f"collected_at: {collected_at}\n"
        f"content_hash: {digest}\n"
        "-->\n\n"
    )


def parse_header(text: str) -> dict[str, str]:
    """读回归属头（幂等比对与索引重建用）。"""
    if not text or not text.startswith("<!-- memory-meta"):
        return {}
    end = text.find("-->")
    if end < 0:
        return {}
    result: dict[str, str] = {}
    for line in text[len("<!-- memory-meta"):end].splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        result[key.strip()] = value.strip()
    return result


def strip_header(text: str) -> str:
    """去掉归属头，只留正文（算 hash 用）。"""
    if text.startswith("<!-- memory-meta"):
        end = text.find("-->")
        if end >= 0:
            return text[end + 3:].lstrip("\n")
    return text


def parse_memory_lines(text: str) -> list[dict[str, str]]:
    """解析 _tenant.md 里「## 记忆」段已有的条目，重写时保留。"""
    items: list[dict[str, str]] = []
    if not text:
        return items
    index = text.find(MEMORY_SECTION)
    if index < 0:
        return items
    tail = text[index + len(MEMORY_SECTION):]
    stop = re.search(r"\n##\s", tail)
    block = tail[: stop.start()] if stop else tail
    for line in block.splitlines():
        found = _MEMORY_LINE.match(line.strip())
        if found:
            items.append({k: v.strip() for k, v in found.groupdict().items()})
    return items


def render_tenant_md(tenant: str, aliases: list[str], items: list[dict[str, str]]) -> str:
    """生成 _tenant.md。条目按日期倒序、按链接去重。"""
    seen: set[str] = set()
    unique: list[dict[str, str]] = []
    for item in sorted(items, key=lambda x: x.get("date", ""), reverse=True):
        link = item.get("link", "")
        if not link or link in seen:
            continue
        seen.add(link)
        unique.append(item)

    owners: dict[str, int] = {}
    for item in unique:
        owners[item.get("owner", "?")] = owners.get(item.get("owner", "?"), 0) + 1

    lines = [
        "---",
        f"tenant: {tenant}",
        f"aliases: [{', '.join(aliases)}]",
        "---",
        "",
        f"# {tenant}",
        "",
        "## 概况",
        "",
        f"- 记忆条数：{len(unique)}",
        f"- 贡献者：{'、'.join(f'{k}({v})' for k, v in sorted(owners.items()))}" if owners else "- 贡献者：—",
        "",
        MEMORY_SECTION,
        "",
        "（由控制台自动生成，按时间倒序）",
        "",
    ]
    for item in unique:
        lines.append(
            f"- **{item.get('date', '')}** · [{item.get('title', '')}]({item.get('link', '')})"
            f" · by {item.get('owner', '')}"
        )
    return "\n".join(lines) + "\n"


def _write_with_retry(client: OVClient, key: str, uri: str, body: str) -> None:
    """写文件，遇到 409 资源忙就退避重试。

    OV 的写入是异步处理（语义/向量索引），刚写完立刻再写同一路径会 409。
    """
    for attempt in range(len(WRITE_RETRY_DELAYS) + 1):
        try:
            client.write_text(key, uri, body)
            return
        except OVError as exc:
            busy = exc.status == 409 or "busy" in str(exc).lower()
            if not busy or attempt >= len(WRITE_RETRY_DELAYS):
                raise
            time.sleep(WRITE_RETRY_DELAYS[attempt])


def grep_text_candidates(client: OVClient, user_id: str, index: Any) -> set[str]:
    """一次服务端 grep 扫出所有正文提到租户名的记忆 URI。

    为什么不逐文件读全文：1377 条逐读要跑几分钟，而 grep 一次只要几秒。
    合并所有租户别名成一条正则，一次搜完——按租户分开搜要 10 次调用。
    """
    from src.domain.tenantmem.rules import build_tenant_patterns

    patterns = build_tenant_patterns(index)
    if not patterns:
        return set()
    combined = "|".join(f"(?:{piece})" for piece in patterns.values())
    try:
        user_key = client.user_key(user_id)
        result = client._request(
            "POST", "/api/v1/search/grep", user_key,
            body={"uri": f"viking://user/{user_id}/memories",
                  "pattern": combined, "node_limit": 500,
                  "case_insensitive": True},
        )
    except OVError:
        return set()      # grep 不可用就当没有正文候选，不影响标题匹配

    items = result if isinstance(result, list) else (
        result.get("matches") or result.get("results") or [])
    out: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        uri = str(item.get("uri") or item.get("path") or "")
        if uri.endswith(".md"):
            out.add(uri)
    return out


def delete_with_retry(client: OVClient, key: str, uri: str) -> str:
    """删文件，遇到 409 资源忙就退避重试。

    返回 "deleted" / "missing"（本来就不在，等同撤销成功）/ "failed"（重试耗尽）。
    删除和写入一样会撞上异步索引的锁，不重试会有残留。
    """
    for attempt in range(len(WRITE_RETRY_DELAYS) + 1):
        try:
            client.delete_path(key, uri, recursive=False)
            return "deleted"
        except OVError as exc:
            if exc.status in (404, 403):
                return "missing"
            busy = exc.status == 409 or "busy" in str(exc).lower()
            if not busy or attempt >= len(WRITE_RETRY_DELAYS):
                return "failed"
            time.sleep(WRITE_RETRY_DELAYS[attempt])
    return "failed"


def delete_dir_with_retry(client: OVClient, key: str, uri: str) -> str:
    """整目录递归删除（比逐个删快得多：一次索引更新顶 N 次）。"""
    for attempt in range(len(WRITE_RETRY_DELAYS) + 1):
        try:
            client.delete_path(key, uri, recursive=True)
            return "deleted"
        except OVError as exc:
            if exc.status in (404, 403):
                return "missing"
            busy = exc.status == 409 or "busy" in str(exc).lower()
            if not busy or attempt >= len(WRITE_RETRY_DELAYS):
                return "failed"
            time.sleep(WRITE_RETRY_DELAYS[attempt])
    return "failed"


def list_memory_files(client: OVClient, key: str, tenant: str) -> list[str]:
    """列某租户 memory/ 下的实际文件名。"""
    prefix = tenant_uri(tenant, MEMORY_SUBDIR)
    try:
        nodes = client.list_tree(key, prefix)
    except OVError:
        return []
    names = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("isDir"):
            continue
        name = str(node.get("rel_path") or node.get("name") or "").strip("/")
        if name and "/" not in name and name.endswith(".md"):
            names.append(name)
    return names


def _read_existing(client: OVClient, key: str, uri: str) -> str:
    """读已有文件；不存在返回空串。

    409（资源忙）也重试：上一批刚撤销完时索引还没稳定，
    这时去读会撞锁，不重试会让整次归集失败。
    """
    for attempt in range(len(WRITE_RETRY_DELAYS) + 1):
        try:
            return client.read_uri(key, uri)
        except OVError as exc:
            if exc.status in (404, 403):
                return ""
            busy = exc.status == 409 or "busy" in str(exc).lower()
            if not busy or attempt >= len(WRITE_RETRY_DELAYS):
                raise
            time.sleep(WRITE_RETRY_DELAYS[attempt])
    return ""


def collect_entry(client: OVClient, key: str, entry: dict[str, Any],
                  match: Any, *, collected_at: str, dry_run: bool) -> EntryResult:
    """归集单条记忆。"""
    result = EntryResult(uri=entry["uri"], user_id=entry["user_id"],
                         tenant=match.tenant, matched_alias=match.alias,
                         matched_in=getattr(match, "matched_in", "title"))
    try:
        body = client.read_content(entry["user_id"], entry["uri"])
    except OVError as exc:
        result.action = "error"
        result.error = f"读原文失败：{exc}"
        return result

    result.title = _title_from_body(body)
    digest = content_hash(body)
    result.content_hash = digest

    # 敏感词守卫：不复制正文，只留索引
    if contains_sensitive(body):
        result.action = "unmasked"
        result.target = ""
        return result

    owner = entry["user_id"]
    filename = f"{owner}-{slug(result.title or entry.get('title') or '')}.md"
    target = tenant_uri(match.tenant, MEMORY_SUBDIR, filename)

    # 同名不同源：不同记忆可能提炼出同一个标题（如都叫 Summary），
    # 直接写会互相覆盖。加源 URI 的短 hash 区分——按源算所以稳定，不影响幂等。
    existing = _read_existing(client, key, target)
    if existing:
        same_source = parse_header(existing).get("source", "") == entry["uri"]
        if not same_source:
            suffix = content_hash(entry["uri"])[-8:]
            filename = f"{owner}-{slug(result.title or entry.get('title') or '')}-{suffix}.md"
            target = tenant_uri(match.tenant, MEMORY_SUBDIR, filename)
            existing = _read_existing(client, key, target)

    result.target = target
    if existing:
        old = parse_header(existing).get("content_hash", "")
        if old == digest:
            result.action = "skipped"
            return result

    if dry_run:
        result.action = "copied"
        return result

    header = build_header(
        owner=owner, source=entry["uri"], category=entry.get("category", ""),
        tenant=match.tenant, matched_alias=match.alias,
        collected_at=collected_at, digest=digest,
        matched_in=getattr(match, "matched_in", "title"),
    )
    try:
        _write_with_retry(client, key, target, header + body)
    except OVError as exc:
        result.action = "error"
        result.error = f"写副本失败：{exc}"
        return result

    result.action = "copied"
    return result


def collect_user(client: OVClient, key: str, user_id: str, index: Any, *,
                 limit: int = 200, dry_run: bool = True,
                 collected_at: str = "", deep: bool = False,
                 on_result: Any = None, rewrite_index: bool = True,
                 use_text: bool = True) -> UserStats:
    """归集一个用户。返回统计与逐条结果（含疑似租户线索）。

    on_result：逐条回调（收 EntryResult）。批次账本靠它边写边记，
    这样即使中途崩了，已写入的副本也都有记录、能撤。

    use_text：是否做正文匹配。开启后会先跑一次服务端 grep 拿候选，
    再对"文件名没命中但正文提到了租户"的记忆做二次判定，标记为弱匹配。
    关掉就退回一期的纯文件名匹配（快、但会漏）。

    rewrite_index：是否在本轮结束时重写 _tenant.md。
    批量跑多个成员时应传 False——否则每个成员都去写同一个租户索引，
    前一个的索引还没重建完，后一个就撞 409。由调用方在一轮结束后统一重建。
    """
    from src.domain.tenantmem.rules import (detect_suspect, is_generic_title,
                                            match_tenant)

    stats = UserStats(user_id=user_id)
    memories = client.list_memories(user_id)
    if limit:
        memories = memories[:limit]
    stats.scanned = len(memories)

    # 正文候选：一次 grep 扫完，后面逐条判定时直接查表
    text_candidates: set[str] = set()
    if use_text and memories:
        text_candidates = grep_text_candidates(client, user_id, index)
        stats.text_candidates = len(text_candidates)

    # 按租户收集索引条目，批次结束后统一重写 _tenant.md
    index_items: dict[str, list[dict[str, str]]] = {}

    for entry in memories:
        # 先用文件名匹配：读全文太贵（1800 条 × 两次 IO 要跑几分钟），
        # 而记忆文件名基本都是标题的 slug，命中率损失很小。
        stem = entry["uri"].rsplit("/", 1)[-1].replace(".md", "")
        probe = {"title": stem, "uri": entry["uri"], "category": entry.get("category", "")}
        match = match_tenant(probe, index)

        # 文件名没命中，但正文 grep 说有租户名 → 读全文做精确判定。
        # 只对候选读（约占全部记忆的 3%），不是全量读。
        if match is None and entry["uri"] in text_candidates:
            try:
                body = client.read_content(user_id, entry["uri"])
            except OVError:
                body = ""
            if body:
                title = _title_from_body(body)
                # 标题是 Summary / 摘要 这类默认名的，正文提到租户名多半是顺带提及，
                # 不作为归集依据（实测会造成多条记忆抢写同一个文件）
                found = (None if is_generic_title(title)
                         else match_tenant({"title": title, "text": body}, index))
                if found is not None:
                    # 标题里没写、正文里写了 → 弱匹配，需人工复核
                    match = type(found)(tenant=found.tenant, alias=found.alias,
                                        source=found.source,
                                        matched_in="text" if found.source != "title" else "title")

        if match is None and deep:
            probe["title"] = _title_of(client, user_id, entry)
            match = match_tenant(probe, index)
        if match is None:
            suspect = detect_suspect(probe, index)
            if suspect:
                stats.suspect += 1
                stats.results.append(EntryResult(
                    uri=entry["uri"], user_id=user_id, action="suspect",
                    error=f"{suspect.hint_zh}（{suspect.hint_en}）"))
            continue

        stats.matched += 1
        result = collect_entry(client, key, {**entry, "title": stem}, match,
                               collected_at=collected_at, dry_run=dry_run)
        stats.results.append(result)
        for name in ("copied", "indexed", "skipped", "unmasked", "error"):
            if result.action == name:
                attr = "failed" if name == "error" else name
                setattr(stats, attr, getattr(stats, attr) + 1)
                break
        if result.matched_in == "text" and result.action in ("copied", "skipped"):
            stats.text_matched += 1

        if on_result:
            on_result(result)

        if result.action in ("copied", "skipped") and result.target:
            # 链接用相对路径，_tenant.md 和 memory/ 是同级
            relative = result.target[len(tenant_uri(match.tenant)):].lstrip("/")
            index_items.setdefault(match.tenant, []).append({
                "date": collected_at[:10],
                "title": result.title or stem,
                "link": f"./{relative}",
                "owner": user_id,
            })

    if not dry_run and rewrite_index:
        for tenant, items in index_items.items():
            _rewrite_index(client, key, tenant, index, items, dry_run)

    return stats


def _title_from_body(body: str) -> str:
    """从正文取标题（第一个 `# ` 行）。"""
    for line in (body or "").splitlines():
        line = line.strip()
        if line.startswith("# "):
            return sanitize_title(line[2:])
    return ""


def _title_of(client: OVClient, user_id: str, entry: dict[str, Any]) -> str:
    """取记忆标题。读正文一次，顺带缓存给后续判定用。"""
    try:
        body = client.read_content(user_id, entry["uri"])
    except OVError:
        return ""
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def rebuild_tenant_index(client: OVClient, key: str, tenant: str,
                        aliases: list[str] | None = None) -> str:
    """按租户目录里的**实际文件**重建 _tenant.md。

    撤销之后不能只从旧索引里删几行——索引和目录一旦不同步，
    越删越乱。直接扫目录重写，结果一定和现实一致。
    """
    prefix = tenant_uri(tenant, MEMORY_SUBDIR)
    try:
        nodes = client.list_tree(key, prefix)
    except OVError:
        nodes = []
    items: list[dict[str, str]] = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("isDir"):
            continue
        name = str(node.get("rel_path") or node.get("name") or "").strip("/")
        if not name or "/" in name or not name.endswith(".md"):
            continue
        uri = f"{prefix}/{name}"
        try:
            meta = parse_header(client.read_uri(key, uri))
        except OVError:
            meta = {}
        items.append({
            "date": (meta.get("collected_at") or "")[:10],
            "title": name[:-3].split("-", 1)[-1],
            "link": f"./{MEMORY_SUBDIR}/{name}",
            "owner": meta.get("owner") or "?",
        })
    # 没有记忆的租户不建空索引：否则撤销完会留下一堆 0 条的租户，
    # 界面上看着像"这些客户有项目"，其实什么都没有。
    if not items:
        try:
            client.delete_path(key, tenant_uri(tenant, TENANT_FILE), recursive=False)
        except OVError:
            pass
        return ""

    body = render_tenant_md(tenant, aliases or [], items)
    _write_with_retry(client, key, tenant_uri(tenant, TENANT_FILE), body)
    return body


def _rewrite_index(client: OVClient, key: str, tenant: str, index: Any,
                   new_items: list[dict[str, str]], dry_run: bool) -> None:
    """整段重写 _tenant.md 的记忆列表：合并历史条目，按链接去重。"""
    if dry_run:
        return
    uri = tenant_uri(tenant, TENANT_FILE)
    existing = _read_existing(client, key, uri)
    merged = parse_memory_lines(existing) + new_items
    aliases = [alias for alias, name in index.aliases if name == tenant and alias != tenant]
    body = render_tenant_md(tenant, aliases, merged)
    # 内容没变就别写：既能避免 409，也不会无谓触发重新索引
    if body.strip() == (existing or "").strip():
        return
    _write_with_retry(client, key, uri, body)
