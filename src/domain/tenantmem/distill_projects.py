"""从租户记忆提炼项目记忆

**为什么不用 OpenViking 的 compile**：当前版本在 skill 模式下执行到最后阶段会抛
`'AsyncHTTPClient' object has no attribute 'git_diff_paths'`，而环境约定不升级 OV。
所以改成控制台自己调模型——这条路径本来就有（`compose._chat`），是成熟能力。

**做法是"再提炼"而不是"分类"**：
    一期：个人记忆 --(白名单匹配)--> 租户记忆
    这里：租户记忆 --(模型归纳)--> 项目（工作线）记忆卡

好处是租户由**目录**决定，不需要从内容里识别客户名——绕开了一期最大的不确定性。

**防幻觉的硬规则：每条结论必须带源记忆链接。**
模型编不出链接，所以只要校验"链接必须在给定记忆里"，编造内容就写不进去。
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from src.core.ovclient import OVClient, OVError
from src.domain.compose import _chat, vlm_settings
from src.domain.tenantmem.collector import (
    MEMORY_SUBDIR, now_stamp, tenant_uri, _write_with_retry,
)

# 每条记忆喂给模型的正文上限。太长会挤爆上下文，太短又丢关键信息。
BODY_LIMIT = 800
# 每段多少条记忆。实测 8 条一段模型能认真处理完。
SEGMENT_SIZE = 8
# 单次提炼最多读多少条，避免一个租户几百条时跑到天荒地老
MAX_MEMORIES = 60
# 一个租户最多产出多少个项目，防止模型把每条记忆都当成一个项目
MAX_PROJECTS = 12

PROJECTS_SUBDIR = "projects"

# 模型调用并行度。串行跑 32 条记忆要 6 分钟，4 路能压到 2 分钟以内。
WORKERS = 4

# 模型返回的 JSON 可能被 ```json 包裹
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


@dataclass
class TenantMemory:
    """喂给模型的一条租户记忆。"""

    filename: str
    uri: str
    title: str
    body: str
    date: str = ""


@dataclass
class ProjectDraft:
    """提炼出的一个项目（工作线）。"""

    name: str
    summary: str = ""
    timeline: list[dict[str, Any]] = field(default_factory=list)
    pitfalls: list[dict[str, Any]] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "summary": self.summary,
                "timeline": self.timeline, "pitfalls": self.pitfalls,
                "sources": self.sources}


def _extract_json(text: str) -> dict[str, Any] | None:
    """从模型输出里抠 JSON。模型经常带解释文字或 ``` 围栏。"""
    if not text:
        return None
    match = _FENCE.search(text)
    candidate = match.group(1) if match else text
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(candidate[start:end + 1])
    except (ValueError, TypeError):
        return None


def read_tenant_memories(client: OVClient, key: str, tenant: str,
                         limit: int = MAX_MEMORIES) -> list[TenantMemory]:
    """读某个租户下的全部记忆（带正文截断）。"""
    prefix = tenant_uri(tenant, MEMORY_SUBDIR)
    try:
        nodes = client.list_tree(key, prefix)
    except OVError:
        return []
    files = [n for n in nodes
             if isinstance(n, dict) and not n.get("isDir")
             and str(n.get("rel_path") or n.get("name") or "").endswith(".md")]
    files = files[:limit]

    out: list[TenantMemory] = []
    for node in files:
        name = str(node.get("rel_path") or node.get("name")).strip("/")
        uri = f"{prefix}/{name}"
        try:
            text = client.read_uri(key, uri)
        except OVError:
            continue
        title = ""
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("# "):
                title = line[2:].strip()
                break
        # 去掉归属头，正文只留前 BODY_LIMIT 字
        body = text
        if body.startswith("<!-- memory-meta"):
            end = body.find("-->")
            if end >= 0:
                body = body[end + 3:].lstrip("\n")
        out.append(TenantMemory(filename=name, uri=uri,
                                title=title or name.replace(".md", ""),
                                body=body.strip()[:BODY_LIMIT]))
    return out


def _memory_block(memories: list[TenantMemory]) -> str:
    """把一段记忆拼成给模型看的文本。"""
    lines = []
    for index, item in enumerate(memories, 1):
        lines.append(f"### [{index}] {item.title}")
        lines.append(f"文件：{item.filename}")
        if item.body:
            lines.append(item.body)
        lines.append("")
    return "\n".join(lines)


SEGMENT_PROMPT = """你在帮团队整理某个客户（租户）的项目记忆。
下面是这个客户的一批工作记忆。请归纳出这批记忆涉及哪些【工作线】。

工作线 = 一组需求共同作用的那块业务能力，它们会互相影响（改一个要考虑另一个）。

要求：
1. 一个工作线通常包含 2 条以上记忆；只有 1 条记忆的，不要单独成线
2. 如果一条线包含 5 条以上记忆且主题明显跨越两件事，拆成两条
3. 只能基于给定内容，不要编造
4. 每条工作线给出：名称、一句话说明、包含哪些记忆（用文件名）
5. **只保留"为这个客户做的业务改造"。以下不要归入任何工作线**：
   - 内部工具/平台的开发（比如"记忆引擎""控制台""归集验证"这类）
   - 只是正文里顺带提到这个客户名字、但实际工作是别的事
   - 通用技术经验（排查某个 bug 但没有客户业务背景）

只输出 JSON，格式：
{{"projects": [{{"name": "门店地图", "summary": "一句话说明",
  "memory_files": ["文件1.md", "文件2.md"]}}]}}

记忆列表：
{block}
"""


def identify_projects(memories: list[TenantMemory],
                      settings: dict[str, Any]) -> list[ProjectDraft]:
    """分段让模型归纳工作线，再合并同名/近义的。"""
    if not memories:
        return []

    valid_files = {item.filename for item in memories}
    collected: list[ProjectDraft] = []

    segments = [memories[i:i + SEGMENT_SIZE]
                for i in range(0, len(memories), SEGMENT_SIZE)]

    def run_segment(segment: list[TenantMemory]) -> list[ProjectDraft]:
        prompt = SEGMENT_PROMPT.format(block=_memory_block(segment))
        try:
            raw = _chat([{"role": "user", "content": prompt}], settings, timeout=150,
                          attempts=2, total_budget=240)
        except OVError:
            return []                                  # 一段失败不影响其它段
        data = _extract_json(raw) or {}
        out: list[ProjectDraft] = []
        for item in (data.get("projects") or [])[:MAX_PROJECTS]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            # 只保留确实在这批记忆里的文件名 —— 模型编的文件名直接丢
            files = [f for f in (item.get("memory_files") or []) if f in valid_files]
            out.append(ProjectDraft(name=name,
                                    summary=str(item.get("summary") or "").strip(),
                                    sources=files))
        return out

    # 分段并发：串行要 6 分钟，4 路并行压到 2 分钟内
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for part in pool.map(run_segment, segments):
            collected.extend(part)

    return _merge_with_model(collected, settings)


MERGE_PROMPT = """下面是从某个客户的一批工作记忆里归纳出的候选工作线。
因为是分段归纳的，**同一件事可能被拆成了多条**。请把重复的合并起来。

要求：
1. 只合并确实指向同一件事的（同一块业务能力、改的是同一批表或模块）
2. 不要合并只是"相关"但其实是两条不同线的
3. 合并后起一个准确的名字（可以基于成员里信息最全的那个）
4. 每条候选都必须出现在某个分组里，不要漏

只输出 JSON：
{{"groups": [{{"name": "合并后的名称", "members": [0, 2, 3]}}]}}

候选列表：
{block}
"""


def _merge_with_model(drafts: list[ProjectDraft],
                      settings: dict[str, Any]) -> list[ProjectDraft]:
    """让模型做一次全局去重。

    为什么不用机械规则：分段归纳会让同一件事在不同段里叫不同名字，
    而它们的来源记忆往往只是部分重叠，靠"名称相同/重合度>50%"合并不掉。
    实测 32 条记忆产出 9 个项目，其中 3 个是同一件事（派生字段空值）。
    """
    if len(drafts) <= 1:
        return drafts

    block = "\n".join(
        f"[{index}] {d.name}\n    说明：{d.summary[:120]}\n"
        f"    涉及记忆：{', '.join(d.sources[:5])}"
        for index, d in enumerate(drafts))
    try:
        raw = _chat([{"role": "user", "content": MERGE_PROMPT.format(block=block)}],
                    settings, timeout=150,
                          attempts=2, total_budget=240)
    except OVError:
        return _merge_similar(drafts)                  # 模型挂了退回机械合并

    data = _extract_json(raw) or {}
    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        return _merge_similar(drafts)

    merged: list[ProjectDraft] = []
    used: set[int] = set()
    for group in groups:
        if not isinstance(group, dict):
            continue
        members = [m for m in (group.get("members") or [])
                   if isinstance(m, int) and 0 <= m < len(drafts) and m not in used]
        if not members:
            continue
        used.update(members)
        picked = [drafts[m] for m in members]
        # 名称取组内最长的一个（信息量最大）
        name = str(group.get("name") or "").strip() or max(
            picked, key=lambda d: len(d.name)).name
        merged.append(ProjectDraft(
            name=name,
            summary=max((p.summary for p in picked), key=len, default=""),
            sources=sorted({s for p in picked for s in p.sources}),
        ))

    # 模型漏掉的候选原样保留，不能因为它的疏忽丢数据
    for index, draft in enumerate(drafts):
        if index not in used:
            merged.append(draft)
    return merged[:MAX_PROJECTS]


def _merge_similar(drafts: list[ProjectDraft]) -> list[ProjectDraft]:
    """合并名称相同或高度重叠的记录。

    分段的副作用是同一条线在不同段里叫法可能不同，合并阶段按
    "名称相同 or 记忆高度重叠" 归并。
    """
    merged: list[ProjectDraft] = []
    for draft in drafts:
        target = None
        for exist in merged:
            if exist.name == draft.name:
                target = exist
                break
            # 记忆重合度 > 50% 视为同一条线
            a, b = set(exist.sources), set(draft.sources)
            if a and b and len(a & b) / max(1, len(a | b)) > 0.5:
                target = exist
                break
        if target is None:
            merged.append(draft)
            continue
        target.sources = sorted(set(target.sources) | set(draft.sources))
        if not target.summary:
            target.summary = draft.summary
    return merged[:MAX_PROJECTS]


CARD_PROMPT = """你在为一组工作记忆写一份"项目记忆卡"，读者是团队的工程师。

工作线名称：{name}
说明：{summary}

下面是这条工作线相关的记忆：

{block}

要求：
1. 提炼出：这条线在做什么、关键决策与时间线、踩过的坑
2. **每一条结论必须标注来源文件名**，格式 sources: ["文件名.md"]
3. 只能基于给定内容，不要编造；拿不准的放到 uncertain 数组里
4. 每条结论一句话，不要写长段落

只输出 JSON：
{{"summary": "这条线在做什么（一句话）",
  "timeline": [{{"date": "2026-11-13", "text": "结论", "sources": ["文件.md"]}}],
  "pitfalls": [{{"text": "踩过的坑", "sources": ["文件.md"]}}],
  "uncertain": ["拿不准的点"]}}
"""


def build_cards(drafts: list[ProjectDraft], memories: list[TenantMemory],
                settings: dict[str, Any]) -> list[ProjectDraft]:
    """为每条工作线生成记忆卡内容（并发，串行会慢一倍以上）。"""
    by_file = {item.filename: item for item in memories}

    def run_card(draft: ProjectDraft) -> None:
        related = [by_file[f] for f in draft.sources if f in by_file]
        if not related:
            return
        prompt = CARD_PROMPT.format(name=draft.name, summary=draft.summary,
                                    block=_memory_block(related))
        try:
            raw = _chat([{"role": "user", "content": prompt}], settings, timeout=150,
                          attempts=2, total_budget=240)
        except OVError:
            return
        data = _extract_json(raw) or {}
        if data.get("summary"):
            draft.summary = str(data["summary"]).strip()
        valid = {item.filename for item in related}
        for key in ("timeline", "pitfalls"):
            kept = []
            for entry in (data.get(key) or []):
                if not isinstance(entry, dict):
                    continue
                sources = [s for s in (entry.get("sources") or []) if s in valid]
                if not sources:
                    continue            # 没有出处的结论一律丢掉
                kept.append({"date": str(entry.get("date") or "").strip(),
                             "text": str(entry.get("text") or "").strip(),
                             "sources": sources})
            setattr(draft, key, kept)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        list(pool.map(run_card, drafts))
    return drafts


def render_card(tenant: str, draft: ProjectDraft) -> str:
    """把一条工作线渲染成 Markdown 记忆卡。"""
    lines = [
        "---",
        f"tenant: {tenant}",
        f"project: {draft.name}",
        f"generated_at: {now_stamp()}",
        "---",
        "",
        f"# {tenant} · {draft.name}",
        "",
        "> 本文件由控制台从租户记忆提炼生成，每条结论都带源记忆链接。",
        "",
        "## 这条工作线在做什么",
        "",
        draft.summary or "（模型未给出说明）",
        "",
    ]
    if draft.timeline:
        lines += ["## 关键决策与时间线", ""]
        for entry in draft.timeline:
            date = f"{entry['date']} " if entry.get("date") else ""
            links = "、".join(f"[{s}](../../memory/{s})" for s in entry["sources"])
            lines.append(f"- {date}{entry['text']}  \n  {links}")
        lines.append("")
    if draft.pitfalls:
        lines += ["## 踩过的坑", ""]
        for entry in draft.pitfalls:
            links = "、".join(f"[{s}](../../memory/{s})" for s in entry["sources"])
            lines.append(f"- {entry['text']}  \n  {links}")
        lines.append("")
    if not draft.timeline and not draft.pitfalls:
        lines += ["## 相关记忆", ""]
        for name in draft.sources:
            lines.append(f"- [{name}](../../memory/{name})")
        lines.append("")
    return "\n".join(lines) + "\n"


def project_uri(tenant: str, name: str) -> str:
    """项目记忆卡的 URI。目录名做简单清洗，避免路径分隔符。"""
    safe = re.sub(r"[\\/:*?\"<>|\s]+", "-", name).strip("-")[:40] or "project"
    return tenant_uri(tenant, PROJECTS_SUBDIR, safe, "README.md")


def write_cards(client: OVClient, key: str, tenant: str,
                drafts: list[ProjectDraft], *, dry_run: bool = True) -> list[dict[str, Any]]:
    """写项目记忆卡。按项目名覆盖写，重跑不会膨胀。"""
    results: list[dict[str, Any]] = []
    for draft in drafts:
        uri = project_uri(tenant, draft.name)
        body = render_card(tenant, draft)
        item = {"name": draft.name, "uri": uri,
                "timeline": len(draft.timeline), "pitfalls": len(draft.pitfalls),
                "sources": len(draft.sources), "written": False}
        if not dry_run:
            try:
                _write_with_retry(client, key, uri, body)
                item["written"] = True
            except OVError as exc:
                item["error"] = str(exc)[:200]
        results.append(item)
    return results


def distill_tenant(client: OVClient, tenant: str, *,
                   dry_run: bool = True) -> dict[str, Any]:
    """提炼一个租户：读记忆 → 归纳工作线 → 生成记忆卡 → 写回。"""
    key, _ = client.admin_key()
    settings = vlm_settings()
    if not settings.get("api_key"):
        raise OVError(500, "缺少模型配置（ov.conf 的 vlm 段），无法提炼")

    memories = read_tenant_memories(client, key, tenant)
    if not memories:
        return {"tenant": tenant, "memories": 0, "projects": [], "dry_run": dry_run}

    drafts = identify_projects(memories, settings)
    drafts = build_cards(drafts, memories, settings)
    written = write_cards(client, key, tenant, drafts, dry_run=dry_run)

    return {
        "tenant": tenant,
        "memories": len(memories),
        "projects": [d.to_dict() for d in drafts],
        "written": written,
        "dry_run": dry_run,
    }
