"""统一特征提取层：四类记忆结构不同，但匹配只需要同一组字段。

**为什么要这一层**：cases 有 `## Task Signature`，experiences 有 `## Situation`，
events 用一级 `# Summary`，entities 是「标题下第一段」—— 结构完全不同。
如果让规则引擎直接面向原始正文，每条规则都得自己兼容四种结构，改一处漏三处。

这里把它们统一成 `MemoryFeature`，规则引擎只认这六个字段。

**实测依据（两个环境 1877 条）**：
    - 无 frontmatter（0/152），所以不能指望元数据字段，只能从正文抽
    - events 按 `events/YYYY/MM/DD/` 三层日期分层，路径就是最可靠的日期来源
    - cases 的 Input/Rubric 是 JSON 且 10/10 可解析，但规则匹配用不到，不做解析

**容错原则**：结构缺失时不报错、返回兜底值。结构漂移时加别名，不改调用方。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# 正文匹配用的最大长度。全文进内存对 1000 条就是几十 MB，
# 而规则关键词几乎总在开头 4000 字内出现。
MATCH_TEXT_LIMIT = 4000
# 兜底摘要长度：结构缺失时截正文开头
FALLBACK_SUMMARY_CHARS = 300

# 路径里的日期：events/2026/11/23/xxx.md
_PATH_DATE = re.compile(r"/(\d{4})/(\d{2})/(\d{2})/")
# 正文里的日期：2026-11-23
_BODY_DATE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
# markdown 链接目标
_LINK_TARGET = re.compile(r"\]\(([^)\s]+)\)")
# 链接目标路径里出现的记忆类别
_LINK_CATEGORY = re.compile(r"/(cases|experiences|events|entities|preferences)/")
# 记忆类别全集（配置里做校验用）
KNOWN_CATEGORIES = ("cases", "experiences", "events", "entities", "preferences")
# 一级标题
_H1 = re.compile(r"^#\s+(.+)$", re.MULTILINE)
# 二、三级小节标题
_SECTION = re.compile(r"^(#{2,3})\s+(.+?)\s*$", re.MULTILINE)
# 常见小标题别名：同一含义在不同类别/不同版本里的写法
SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "task_signature": ("task signature", "任务签名", "任务"),
    "summary": ("summary", "摘要", "概览", "概述"),
    "situation": ("situation", "情境", "背景", "场景"),
    "description": ("description", "描述", "说明"),
    "status": ("status", "状态"),
}


@dataclass(frozen=True)
class MemoryFeature:
    """一条记忆的匹配视图。字段就是规则引擎能用的全部。"""

    uri: str
    user_id: str
    category: str
    title: str
    summary: str
    date: str = ""
    chars: int = 0
    text: str = ""
    # 这条记忆链接到了哪些类别的记忆。
    # 实测真实格式是 `[名字](../experiences/xxx.md)` —— 路径里带类别，
    # 所以不用读目标文件就能判断「它关联的是经验还是案例」。
    link_categories: tuple[str, ...] = ()

    def match_input(self) -> dict[str, Any]:
        """转成规则引擎认识的字典。"""
        return {
            "uri": self.uri, "user_id": self.user_id, "category": self.category,
            "title": self.title, "summary": self.summary, "date": self.date,
            "chars": self.chars, "text": self.text,
            "link_categories": self.link_categories,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.match_input(), "text": self.text[:200]}


def _first_h1(body: str) -> str:
    found = _H1.search(body or "")
    return found.group(1).strip() if found else ""


def section_body(body: str, names: tuple[str, ...], *, max_chars: int = 0) -> str:
    """取某个小节的正文（到下一个同级或更高级标题为止）。

    names 是别名集合，命中第一个就返回 —— 结构漂移时加别名即可，不用改调用方。
    """
    text = body or ""
    wanted = {name.lower() for name in names}
    matches = list(_SECTION.finditer(text))
    for index, found in enumerate(matches):
        title = found.group(2).strip().lower()
        # 去掉编号前缀：`1. Summary`、`## 一、摘要`
        title = re.sub(r"^[\d一二三四五六七八九十.、)（）\s]+", "", title).strip()
        if title not in wanted:
            continue
        level = len(found.group(1))
        start = found.end()
        end = len(text)
        for nxt in matches[index + 1:]:
            if len(nxt.group(1)) <= level:
                end = nxt.start()
                break
        chunk = text[start:end].strip()
        return chunk[:max_chars] if max_chars else chunk
    return ""


def _compact(text: str) -> str:
    """压掉空行和多余空白：摘要要能一行展示完。"""
    return re.sub(r"\s+", " ", (text or "")).strip()


def extract_summary_detail(category: str, body: str) -> tuple[str, str]:
    """按类别分派取摘要，同时返回**来源**。

    来源是给验收用的：光统计「非空率」没有意义——兜底截断也非空，
    但截断的前 300 字往往是 markdown 表格或 JSON 残片，规则拿它匹配会误判。
    所以要看的是「结构命中率」：有多少条真的命中了按类别定义的小节。

    分派表是实测出来的：
        cases        `## Task Signature` → `## Summary` → 正文
        experiences  `## Situation` → 正文
        events       `# Summary`（一级）→ `## Summary` → 正文
        entities     标题下第一段 → `## Description` → 正文
    """
    text = body or ""
    kind = (category or "").lower()

    def take(names: tuple[str, ...], label: str) -> tuple[str, str] | None:
        chunk = _compact(section_body(text, names))
        return (chunk[:FALLBACK_SUMMARY_CHARS], label) if chunk else None

    if kind == "cases":
        for names, label in ((SECTION_ALIASES["task_signature"], "section:task_signature"),
                             (SECTION_ALIASES["summary"], "section:summary")):
            hit = take(names, label)
            if hit:
                return hit
    elif kind == "experiences":
        hit = take(SECTION_ALIASES["situation"], "section:situation")
        if hit:
            return hit
    elif kind == "events":
        # events 的写法是 `# Summary` 下面紧跟一句总结，再是 `# 日期 ChatLog:`
        found = _H1.search(text)
        if found and found.group(1).strip().lower() in SECTION_ALIASES["summary"]:
            rest = text[found.end():]
            nxt = _H1.search(rest)
            chunk = _compact(rest[:nxt.start()] if nxt else rest)
            if chunk:
                return chunk[:FALLBACK_SUMMARY_CHARS], "h1:summary"
        hit = take(SECTION_ALIASES["summary"], "section:summary")
        if hit:
            return hit
    elif kind == "entities":
        # entities 是「# 名称」后紧跟一段介绍
        found = _H1.search(text)
        if found:
            rest = text[found.end():]
            stop = _SECTION.search(rest) or _H1.search(rest)
            chunk = _compact(rest[:stop.start()] if stop else rest)
            if chunk:
                return chunk[:FALLBACK_SUMMARY_CHARS], "h1:lead"
        hit = take(SECTION_ALIASES["description"], "section:description")
        if hit:
            return hit

    # 兜底：去掉标题行，取正文前 N 字
    body_only = _H1.sub("", text, count=1 if _H1.search(text) else 0)
    return _compact(body_only)[:FALLBACK_SUMMARY_CHARS], "fallback"


def extract_summary(category: str, body: str) -> str:
    """按类别分派取摘要；结构缺失时截正文，永不返回空串（除非正文也空）。"""
    return extract_summary_detail(category, body)[0]


# 这些一级标题是模板产物，不带信息量。events 的正文一律以 `# Summary` 开头，
# 于是 ALL events 的标题都会变成 "Summary" —— 界面上满屏 Summary、文件名互相覆盖、
# 判定时也拿不到有意义的标题。命中这些词就回退到文件名（文件名才是真名字）。
GENERIC_TITLES = {
    "summary", "摘要", "总结", "概览", "概述", "overview",
    "untitled", "无标题", "readme", "index", "文档",
}


def extract_title(body: str, uri: str = "") -> str:
    """标题：正文第一个 `# ` 行；通用模板标题（Summary 等）或没有标题时用文件名。"""
    title = (_first_h1(body) or "").strip()
    if title and title.lower() not in GENERIC_TITLES:
        return title
    stem = (uri or "").rsplit("/", 1)[-1]
    return stem[:-3] if stem.endswith(".md") else stem


def extract_date(uri: str = "", body: str = "") -> str:
    """日期三级兜底：路径 → 正文 → 空串。

    路径优先：events 的 `events/2026/11/23/` 是写入时确定的，比正文里
    随口提到的日期可靠得多（正文可能引用别的日子）。
    """
    found = _PATH_DATE.search(uri or "")
    if found:
        return f"{found.group(1)}-{found.group(2)}-{found.group(3)}"
    found = _BODY_DATE.search(body or "")
    if found:
        return f"{found.group(1)}-{found.group(2)}-{found.group(3)}"
    return ""


def build_feature(entry: dict[str, Any], body: str) -> MemoryFeature:
    """把一条记忆条目 + 正文，组装成统一特征。

    `chars` 用正文真实长度而不是列表里的 size —— size 是字节数，
    中文一个字 3 字节，用它判断「长文/短文」会系统性偏大三倍。
    """
    uri = str(entry.get("uri") or "")
    category = str(entry.get("category") or "")
    text = body or ""
    return MemoryFeature(
        uri=uri,
        user_id=str(entry.get("user_id") or ""),
        category=category,
        title=extract_title(text, uri),
        summary=extract_summary(category, text),
        date=extract_date(uri, text),
        chars=len(text),
        text=text[:MATCH_TEXT_LIMIT],
        link_categories=extract_link_categories(text),
    )


def extract_link_categories(body: str) -> tuple[str, ...]:
    """这条记忆链接到了哪些类别的记忆。

    实测真实格式：`[租户记忆规则引擎全链路开发](../experiences/xxx.md)`，
    也有 `[名字](../cases/xxx.md)`。**路径里带类别**，所以不用读目标文件
    就能判断「这条案例关联的是经验还是另一条案例」。

    为什么有用：实测 Linked Experiences 覆盖率 100%、平均 1.7 条/篇，
    是 cases 里最稳定的结构特征之一。
    """
    out: list[str] = []
    for found in _LINK_TARGET.finditer(body or ""):
        hit = _LINK_CATEGORY.search(found.group(1))
        if hit and hit.group(1) not in out:
            out.append(hit.group(1))
    return tuple(out)


def cheap_hit(rule: Any, entry: dict[str, Any]) -> bool:
    """不读正文的廉价预判：用文件名和类别先过一遍。

    用途是减少读正文次数。名字里就带项目关键词的记忆占多数，
    先把它们挑出来，剩下的交给 grep 预筛。
    返回 True 表示「值得读正文」，不是最终判定。

    **any_of 里的关键词也必须算**：实测忘了捞 any_of 时 needles 为空，
    这个函数会对全量记忆返回 True，预筛等于没做（1414 条全读了正文）。
    """
    stem = str(entry.get("uri") or "").rsplit("/", 1)[-1]
    stem = stem[:-3] if stem.endswith(".md") else stem
    if rule.match.categories:
        if str(entry.get("category") or "").lower() not in {
                c.lower() for c in rule.match.categories}:
            return False
    needles = list(rule.match.title_contains) + list(rule.match.text_contains) \
        + list(rule.match.summary_contains) + list(rule.match.filename_contains)
    for cond in getattr(rule, "any_of", ()) or ():
        needles += list(cond.title_contains) + list(cond.text_contains) \
            + list(cond.summary_contains) + list(cond.filename_contains)
    if not needles:
        return True
    lowered = stem.lower()
    for needle in needles:
        if needle.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(needle.lower())}(?![a-z0-9])", lowered):
                return True
        elif needle in stem:
            return True
    return False
