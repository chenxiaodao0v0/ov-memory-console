"""租户记忆归集 · 判定规则（纯函数，无 IO）

一期只做一件事：**判断一条记忆属于哪个租户**。

为什么只做租户、不做项目：先把“这是谁的客户”识别准，
再谈“客户下哪个项目”。两件事混在一起时，判定错在哪一层都说不清。

为什么必须用白名单、不能用格式正则：
    实测两个环境 1877 条记忆，`中文（英文简称）` 正则在技术语料上抽出
    144 个“租户名”，全是误报 —— `压缩（gzip）`、`虚拟结构（virtual structure）`、
    `报表中心虚拟模型`…… 因为括号注音是技术文档的常规写法，与租户命名撞车。
    所以顺序必须反过来：先有名单，再拿名单去匹配。

为什么没有第二层判定：一期的全部复杂度都集中在“匹配租户”这一个函数里，
这样命中错了只需改白名单，不用怀疑是后面的规则出了问题。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

# 疑似检测用的格式正则。**只用于扩充白名单，不参与归集**。
# 抽出来给人工看“这些像租户但不在名单里”，确认后补进配置。
SUSPECT_RE = re.compile(
    r"([\u4e00-\u9fa5]{2,6})\s*[（(]\s*([A-Za-z][A-Za-z0-9_-]{2,15})\s*[)）]"
)

# 格式正则会在技术语料上大量误报，这些是实测抓出来的高频噪声词。
# 不是完备的停用词表，只是把最明显的噪声挡掉，减少人工确认的工作量。
SUSPECT_STOPWORDS = frozenset({
    "压缩", "虚拟", "通用", "平台", "系统", "接口", "版本", "缓存", "模型",
    "结构", "报表", "查询", "字段", "配置", "日志", "服务", "数据", "文件",
})

# 判定时看的字段，按优先级排列：标题最先，正文最后。
# 标题是提炼产物里信息密度最高的地方，正文里提到客户名往往是顺带一提。
MATCH_FIELDS: tuple[str, ...] = ("title", "summary", "text")


@dataclass(frozen=True)
class Match:
    """一次成功的租户匹配。"""

    tenant: str
    alias: str          # 命中的是哪个别名（写进归属头，便于排查误判）
    source: str         # title | summary | text —— 在哪段文本里命中的
    # title=文件名/标题强匹配；text=正文弱匹配（误报概率高，需要人能筛出来复核）
    matched_in: str = "title"


@dataclass(frozen=True)
class Suspect:
    """疑似租户：格式像租户，但不在白名单里。"""

    hint_zh: str
    hint_en: str
    reason: str


@dataclass(frozen=True)
class TenantIndex:
    """预编译的租户索引。

    每次匹配都重排别名会很浪费，所以在外部编译一次、反复使用。
    aliases 按别名长度倒序 —— 长别名优先，避免“星巴克”被更短的别名抢走。
    """

    aliases: tuple[tuple[str, str], ...]     # (alias, tenant)
    tenants: frozenset[str]                  # 全部租户名（含别名对应的租户）


def compile_tenants(raw: dict[str, Iterable[str]]) -> TenantIndex:
    """把配置里的 {租户: [别名...]} 编译成索引。

    租户名本身也算别名 —— 配置里写 `星巴克: [starbucks]` 时，
    标题里出现“星巴克”三个字也应该命中。
    """
    pairs: list[tuple[str, str]] = []
    tenants: set[str] = set()
    for tenant, aliases in (raw or {}).items():
        name = str(tenant).strip()
        if not name:
            continue
        tenants.add(name)
        pairs.append((name, name))
        for alias in aliases or []:
            text = str(alias).strip()
            if text:
                pairs.append((text, name))
    # 长别名优先；同长度时保持配置顺序（dict 在 3.7+ 有序）
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return TenantIndex(aliases=tuple(pairs), tenants=frozenset(tenants))


def build_tenant_patterns(index: TenantIndex) -> dict[str, str]:
    """给每个租户拼一条服务端 grep 用的正则。

    用途：一次调用扫整个记忆目录的正文，找出所有提到租户名的文件，
    不用逐文件读全文（1377 条逐读要几分钟，grep 只要几秒）。

    英文别名必须带词边界，否则 `lego` 会把 `college` 也搜出来。
    """
    grouped: dict[str, list[str]] = {}
    for alias, tenant in index.aliases:
        if alias.isascii():
            piece = rf"(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])"
        else:
            piece = re.escape(alias)
        grouped.setdefault(tenant, []).append(piece)
    return {tenant: "|".join(pieces) for tenant, pieces in grouped.items()}


def match_alias(text: str, alias: str) -> bool:
    """判断一段文本里是否出现某个别名。

    英文别名必须加词边界：`lego` 不能匹配 `college`，
    `bsd` 不能匹配 `lbsdd`。实测这类误配很常见，中文名则直接用子串。
    """
    if not text or not alias:
        return False
    if alias.isascii():
        pattern = rf"(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])"
        return re.search(pattern, text, re.IGNORECASE) is not None
    return alias in text


def _match_in(text: str, index: TenantIndex) -> tuple[str, str] | None:
    """在一段文本里找最长的命中别名，返回 (alias, tenant)。"""
    if not text:
        return None
    for alias, tenant in index.aliases:
        if match_alias(text, alias):
            return alias, tenant
    return None


# 通用标题：这些词本身没有信息量，说明这条记忆的标题是提炼时给的默认名。
# 它们的正文里提到租户名，多半是顺带提及，不能作为归集依据。
GENERIC_TITLES = frozenset({
    "summary", "overview", "index", "readme", "untitled", "untitled document",
    "摘要", "概览", "总结", "无标题", "文档",
})


def is_generic_title(title: str) -> bool:
    """标题是不是"没信息量"的默认名。

    用于正文弱匹配的前置过滤：实测多条记忆标题都叫 `Summary`，
    只看正文会互相抢写同一个文件，而且那些匹配基本都是误报。
    """
    text = (title or "").strip().lower()
    if not text:
        return True
    return text in GENERIC_TITLES or len(text) < 4


def match_tenant(entry: dict[str, Any], index: TenantIndex) -> Match | None:
    """判定一条记忆属于哪个租户。命中返回 Match，否则 None。

    按 title → summary → text 的顺序看，第一个命中的字段即定案：
    标题里写了客户名，正文里又提到另一个客户时，以标题为准。
    """
    for field in MATCH_FIELDS:
        text = str(entry.get(field) or "")
        hit = _match_in(text, index)
        if hit:
            alias, tenant = hit
            return Match(tenant=tenant, alias=alias, source=field)
    return None


def detect_suspect(entry: dict[str, Any], index: TenantIndex) -> Suspect | None:
    """找“像租户但不在白名单”的样本，作为扩充白名单的线索。

    只在标题里找：正文里括号注音太多，噪声会淹没真信号。
    已经在白名单里的中文名不报（说明已覆盖）。
    """
    title = str(entry.get("title") or "")
    if not title:
        return None
    for found in SUSPECT_RE.finditer(title):
        zh = found.group(1).strip()
        en = found.group(2).strip()
        if zh in SUSPECT_STOPWORDS or zh in index.tenants:
            continue
        return Suspect(hint_zh=zh, hint_en=en,
                       reason="标题含「中文（英文）」格式但不在白名单")
    return None
