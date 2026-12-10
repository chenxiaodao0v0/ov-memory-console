"""项目关键里程碑提炼。

做什么
    把一个项目目录下的记忆副本，按时间线压成 3~N 条「关键里程碑」，
    写回 `_project.md` 的 `## 关键里程碑` 段，供人快速看清项目演进。

为什么不是纯规则
    按周聚类只能切出「这周干了什么」，切不出「哪个是决策、哪个只是干活」。
    里程碑的判定需要理解语义，所以交给大模型；但**结构和防幻觉由代码兜**：
      · 代码负责收集、日期归一、按周分桶预筛（控制 token）
      · 模型只负责挑和概括，**每条必须指回给定清单里的编号**
      · 编号对不上的条目一律丢弃（实测这是唯一能防住编造的手段）

日期取哪个
    记忆副本的 `collected_at` 是**归集时间**，不是事情发生时间。真实时间在正文里。
    取值顺序：正文首个日期 → 源 URI 的 `/memories/<类>/YYYY/MM/DD/` → collected_at。
    走了最后一档的条目标 `approx=True`，界面上说明「以归集时间近似」，不假装精确。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.collector import parse_header, strip_header
from src.domain.tenantmem.features import build_feature
from src.domain.tenantmem.projects import (
    MILESTONE_HEADING,
    MEMORY_SUBDIR,
    load_project,
    project_uri,
    write_card,
)

TZ = timezone(timedelta(hours=8))          # 项目都在国内，按北京时间算「哪天」
PER_WEEK = 2                                # 每个自然周最多留几条进时间线
INPUT_LIMIT = 80                            # 送模型的条数上限（只控输入，不控产出条数）
SUMMARY_CHARS = 160
BODY_SCAN = 1500

_DATE = re.compile(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})")
_URI_DATE = re.compile(r"/memories/[^/]+/(20\d{2})/(\d{2})/(\d{2})/")
_EVIDENCE = re.compile(r"<!--\s*ev:\s*([^>]*?)\s*-->")
_LINE = re.compile(r"^-\s*\*\*(?P<date>[^*]+)\*\*｜(?P<title>[^—]+?)——\s*(?P<summary>.*)$")


def _norm_date(year: str, month: str, day: str) -> str:
    try:
        return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
    except (TypeError, ValueError):
        return ""


def _date_of(body: str, uri: str, collected_at: str) -> tuple[str, bool]:
    """返回 (日期, 是否只是近似)。"""
    lowered = (body or "")[:BODY_SCAN]
    found = _DATE.search(lowered)
    if found:
        value = _norm_date(*found.groups())
        if value:
            return value, False
    found = _URI_DATE.search(uri or "")
    if found:
        value = _norm_date(*found.groups())
        if value:
            return value, False
    if collected_at:
        return str(collected_at)[:10], True
    return "", True


def collect_timeline(client: OVClient, key: str, project_id: str,
                     *, per_week: int = PER_WEEK,
                     limit: int = INPUT_LIMIT) -> list[dict[str, Any]]:
    """读项目记忆副本 → 按周分桶预筛 → 编号后的时间线。"""
    folder = project_uri(project_id, MEMORY_SUBDIR)
    try:
        nodes = client.list_tree(key, folder)
    except OVError:
        return []

    entries: list[dict[str, Any]] = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("isDir"):
            continue
        uri = str(node.get("uri") or "")
        name = uri.rsplit("/", 1)[-1]
        if not name.endswith(".md") or name.startswith("."):
            continue
        try:
            raw = client.read_uri(key, uri)
        except OVError:
            continue
        meta = parse_header(raw)
        body = strip_header(raw)
        category = str(meta.get("category") or "").strip()
        feature = build_feature({"uri": uri, "category": category}, body)
        date, approx = _date_of(body, str(meta.get("source") or uri),
                                str(meta.get("collected_at") or ""))
        entries.append({
            "date": date, "approx": approx, "category": category,
            "title": str(feature.title or name)[:80],
            "summary": re.sub(r"\s+", " ", str(feature.summary or ""))[:SUMMARY_CHARS],
            "file": name,
        })

    # 小项目全收 —— 按周截断只在超过上限时才做。
    # 否则 6 条记忆的小项目会被砍掉一半（实测本地项目 6 条只剩 3 条）。
    if len(entries) <= limit:
        picked = sorted(entries, key=lambda item: (item["date"] or "9999", item["title"]))
        for index, entry in enumerate(picked, 1):
            entry["index"] = index
        return picked

    # 按周分桶：同一周里 trajectories 优先（带决策和边界），events 次之
    buckets: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        day = entry["date"]
        if day:
            try:
                week = datetime.strptime(day, "%Y-%m-%d").isocalendar()
                bucket = f"{week[0]}-W{week[1]:02d}"
            except ValueError:
                bucket = "unknown"
        else:
            bucket = "unknown"
        buckets.setdefault(bucket, []).append(entry)

    picked: list[dict[str, Any]] = []
    for bucket in sorted(buckets, key=lambda name: (name == "unknown", name)):
        room = sorted(buckets[bucket],
                      key=lambda item: (0 if item["category"] == "trajectories" else 1,
                                        item["date"], item["title"]))
        picked.extend(room[:per_week])
    picked = picked[:limit]
    for index, entry in enumerate(picked, 1):
        entry["index"] = index
    return picked


def render_section(milestones: list[dict[str, Any]], *, generated_at: str,
                   source_count: int, backend: str = "genllm") -> str:
    """里程碑列表 → `## 关键里程碑` 段（含可回收的证据注释）。"""
    # 注释放在标题**下面**：extract_section 从标题行开始截取，放上面会被丢掉，
    # 导致重建卡片时「内容不一致」→ 每次编辑都重写 → 撞 OV 的 409 写锁。
    lines = [MILESTONE_HEADING,
             f"<!-- milestones generated_at={generated_at} "
             f"source={source_count} backend={backend} -->"]
    for item in milestones:
        files = ",".join(item.get("evidence_files") or [])
        lines.append(
            f"- **{item['date']}**｜{item['title']} —— {item['summary']}"
            f"（证据 {len(item.get('evidence') or [])} 条）<!-- ev: {files} -->")
        # 结构化细节写成缩进子项（markdown 的二级列表），读起来是一小段复盘
        detail = item.get("detail") or {}
        if detail.get("background"):
            lines.append(f"  - 背景：{detail['background']}")
        actions = detail.get("actions") or []
        if actions:
            lines.append(f"  - 关键动作：{'；'.join(actions)}")
        if detail.get("result"):
            lines.append(f"  - 结论与交付：{detail['result']}")
        if detail.get("impact"):
            lines.append(f"  - 影响与遗留：{detail['impact']}")
    return "\n".join(lines) + "\n"


def parse_section(section: str) -> list[dict[str, Any]]:
    """把里程碑段解析回结构化列表（界面渲染用）。"""
    out: list[dict[str, Any]] = []

    def flush(row: dict[str, Any] | None) -> None:
        if row is not None:
            out.append(row)

    current: dict[str, Any] | None = None
    for raw in (section or "").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        # 缩进子项 = 上一条里程碑的结构化细节（旧格式没有这些行）
        if current is not None and raw[:1] in (" ", "\t"):
            detail = current["detail"]
            if stripped.startswith("- 背景："):
                detail["background"] = stripped[len("- 背景："):].strip()
            elif stripped.startswith("- 关键动作："):
                text = stripped[len("- 关键动作："):].strip()
                detail["actions"] = [piece.strip() for piece in text.split("；") if piece.strip()]
            elif stripped.startswith("- 结论与交付："):
                detail["result"] = stripped[len("- 结论与交付："):].strip()
            elif stripped.startswith("- 影响与遗留："):
                detail["impact"] = stripped[len("- 影响与遗留："):].strip()
            continue

        evidence = _EVIDENCE.search(stripped)
        files = [piece.strip() for piece in (evidence.group(1) if evidence else "").split(",")
                 if piece.strip()]
        cleaned = _EVIDENCE.sub("", stripped).strip()
        cleaned = re.sub(r"（证据 \d+ 条）$", "", cleaned).rstrip()
        found = _LINE.match(cleaned)
        if not found:
            continue
        flush(current)
        current = {
            "date": found.group("date").strip(),
            "title": found.group("title").strip(),
            "summary": found.group("summary").strip(),
            "detail": {},
            "evidence_files": files,
        }
    flush(current)
    return out


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


__all__ = ["collect_timeline", "now_iso", "parse_section", "refine", "render_section"]

def refine(client: OVClient, key: str, project_id: str,
           settings: dict[str, Any] | None = None,
           *, dry_run: bool = False,
           progress: Any = None) -> dict[str, Any]:
    """提炼一个项目的里程碑并写回 `_project.md`。

    一次执行 = 收集时间线 → 1 次模型调用 → 校验 → 整段覆盖写回（幂等）。
    """
    from src.domain.tenantmem.semantic.genllm import extract_milestones

    def step(done: int, total: int, current: str) -> None:
        if callable(progress):
            try:
                progress(done, total, current)
            except Exception:                                # noqa: BLE001
                pass

    project = load_project(client, key, project_id)
    if project is None:
        return {"project_id": project_id, "error": "项目不存在"}

    step(1, 4, "读取项目记忆")
    timeline = collect_timeline(client, key, project_id)
    if not timeline:
        return {"project_id": project_id, "error": "项目里还没有记忆，无法提炼"}

    step(2, 4, "大模型提炼里程碑")
    milestones, dropped, error = extract_milestones(
        project.to_dict(), timeline, settings)
    report: dict[str, Any] = {
        "project_id": project_id,
        "source_count": len(timeline),
        "dropped": dropped,
        "milestones": milestones,
        "dry_run": dry_run,
    }
    if error:
        report["error"] = error
        return report
    if not milestones:
        report["message"] = "材料不足以提炼里程碑，已保留上次结果"
        return report

    step(3, 4, "写回项目卡")
    generated_at = now_iso()
    section = render_section(milestones, generated_at=generated_at,
                             source_count=len(timeline))
    report["generated_at"] = generated_at
    report["section"] = section
    if dry_run:
        return report

    project.milestones_updated_at = generated_at
    project.milestones_source_count = len(timeline)
    write_card(client, key, project, section)
    step(4, 4, "完成")
    return report
