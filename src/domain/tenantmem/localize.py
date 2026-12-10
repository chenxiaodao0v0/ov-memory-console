"""记忆副本的「中文化」：给英文原文补一个中文标题和一句话摘要。

**为什么需要**：池子里有一批 `cases` 是英文写的（`starbucks_course_data_visibility_fix`
这种 slug 标题 + 全英文正文）。归集到项目目录后，中文团队打开只看到一串英文，
没法快速判断这条记忆讲什么。

**做法**：调控制台已有的大模型通道（`compose.vlm_settings()`，公司内网 doubao），
把标题和摘要翻成中文，写进副本头部的 `zh_title` / `zh_summary` 字段，
文件名也用中文。正文保持原文不动 —— 翻译只做「让人看得懂索引」，不改事实。

**成本**：每条一次调用，约 2~4 秒。所以：
    - 只翻「标题和摘要都没有中文」的记忆，中文记忆零成本跳过
    - 同一进程内按内容哈希缓存，同一条记忆不会翻两次
    - 失败不影响归集：拿不到中文就退回英文标题
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping

# 中日韩统一表意文字：判断「有没有中文」
_CJK = re.compile(r"[\u4e00-\u9fff]")
# 模型偶尔会包 ```json
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def has_chinese(text: str) -> bool:
    return bool(_CJK.search(text or ""))


def needs_translation(title: str, summary: str) -> bool:
    """标题和摘要都没有中文时才需要翻。

    标题是英文但摘要已经是中文的（比如记忆正文里混写），不需要再翻。
    """
    if has_chinese(title) or has_chinese(summary):
        return False
    return bool((title or "").strip() or (summary or "").strip())


def _prompt(title: str, summary: str, body_head: str) -> str:
    return (
        "把下面这条英文工程记忆改成中文索引，供中文团队快速判断内容。要求：\n"
        "1) title：不超过 20 个汉字，说清「对什么做了什么」，不要保留英文 slug\n"
        "2) summary：一句话，不超过 60 个汉字，说清背景和结果\n"
        "3) 只输出 JSON：{\"title\": \"...\", \"summary\": \"...\"}\n\n"
        f"英文标题：{title}\n"
        f"英文摘要：{summary[:400]}\n"
        f"正文开头：{body_head[:400]}\n"
    )


def _parse(text: str) -> tuple[str, str] | None:
    raw = (text or "").strip()
    fenced = _FENCE.search(raw)
    if fenced:
        raw = fenced.group(1)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    title = str(data.get("title") or "").strip()
    summary = str(data.get("summary") or "").strip()
    if not title:
        return None
    return title[:40], summary[:160]


def translate(title: str, summary: str, body_head: str,
              settings: Mapping[str, Any],
              cache: dict[str, tuple[str, str]] | None = None) -> tuple[str, str] | None:
    """调大模型生成中文标题/摘要。失败返回 None（调用方退回英文）。"""
    cache = cache if cache is not None else {}
    key = f"{title}\n{summary[:200]}"
    if key in cache:
        return cache[key]
    try:
        from src.domain.compose import _chat

        reply = _chat([{"role": "user", "content": _prompt(title, summary, body_head)}],
                      dict(settings), timeout=90, attempts=2, total_budget=150)
    except Exception:                                        # noqa: BLE001
        return None
    parsed = _parse(reply)
    if parsed is None:
        return None
    cache[key] = parsed
    return parsed


def chinese_block(title: str, summary: str) -> str:
    """在副本正文最前面插入的中文导读块。"""
    lines = [f"# {title}", ""]
    if summary:
        lines += [f"> {summary}", ""]
    lines += ["---", "", "（以下为原文，未改动）", ""]
    return "\n".join(lines)


__all__ = ["chinese_block", "has_chinese", "needs_translation", "translate"]
