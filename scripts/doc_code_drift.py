"""文档 ↔ 代码 一致性扫描。

只回答一个问题：文档里提到的「路由 / 源文件 / 前端文件 / 目录 / 数据库表 / 配置键」
在代码里是否还存在。存在 → 跳过；不存在 → 列出来，人工判断是「历史记录（该加弃用标注）」
还是「现行文档（必须改）」。

已知误报：文档里作为「反面例子」引用的旧名字（如「写得太技术（实现 /api/train 接口）」）
也会被列出来 —— 退出码非 0 只表示「有需要人工确认的引用」，不等于文档错了。

用法：
    python scripts/doc_code_drift.py            # 汇总
    python scripts/doc_code_drift.py --detail   # 每条命中的上下文
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 这些文件是「历史记录」，本来就允许描述已删的东西
HISTORY_ONLY = {
    "CHANGELOG.md", "VERSIONS.md", "HANDOFF.md",
    "EXPERIMENT-attribution.md", "EXPERIMENT-benchmark-20261126.md",
    "EVAL-jev-capability.md", "RESEARCH-magpie-deep-dive.md",
    "RESEARCH-client-config-hub.md", "BACKFLOW-CHECKLIST.md",
    "IMPL-pg-storage.md", "IMPL-project-memory-phase2.md",
    "IMPL-project-memory-engine.md", "团队记忆功能现状与20人评估.md",
}

# 已知的合法历史引用：文档在讲「已删除的东西」或「反面例子」。
# 每一条都必须写清理由；新漂移不许加进来，要改文档。
ALLOWLIST: dict[tuple[str, str], str] = {
    ("docs/DESIGN-project-memory-v2.md", "/api/train (L950)"):
        "作为「写得太技术」的反面例子引用历史接口名",
    ("docs/DESIGN-project-memory-v2.md", "web/rules.js (L716)"):
        "v1 规则卡片与 v2 项目卡片的对比表，历史文件名",
}

ROUTE_RE = re.compile(r"/api/[a-z0-9_\-/]+[a-z0-9_]")
SRC_RE = re.compile(r"\bsrc/[a-z0-9_\-/]+\.py")
WEB_RE = re.compile(r"\bweb/[a-z0-9_\-]+\.(?:js|css|html)")
# 只检查「确定是控制台数据库表」的名字。projects / tenants / messages / products
# 在 OpenViking 里是目录或记忆类别，不是我们的表 —— 混进来全是误报。
TABLE_RE = re.compile(r"`?\b(shared_assets|share_audit|teams|team_members|team_sync|"
                      r"memory_copy|agent_members|agent_clients|agent_events|distill_runs|"
                      r"collect_batch|collect_row|compose_share_cases|project_decisions|"
                      r"schema_version)\b`?")
# 曾经存在、后来删除的表：出现即说明文档在讲已下线的功能
LEGACY_TABLES = {"session_transfers", "messages"}
DIR_RE = re.compile(r"viking://resources/[a-z_\-]+")


def _routes() -> set[str]:
    sys.path.insert(0, str(ROOT))
    import src.views.api_routes as api_routes  # noqa: PLC0415

    return {path.rstrip("/") for _method, path in api_routes.ROUTES}


def _tables() -> set[str]:
    text = (ROOT / "scripts" / "schema.pg.sql").read_text(encoding="utf-8")
    return set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", text))


def _scan(detail: bool) -> int:
    routes = _routes()
    tables = _tables()
    findings: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    docs = sorted(p for p in list((ROOT / "docs").glob("*.md")) + list(ROOT.glob("*.md")))
    for path in docs:
        if path.name in HISTORY_ONLY:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = str(path.relative_to(ROOT)).replace("\\", "/")
        # 文档自己已声明是历史记录 → 讲已删的东西是允许的，跳过
        if any(marker in text[:900] for marker in
               ("废弃", "历史记录", "弃用说明", "已完成", "历史方案")):
            continue
        # 允许的「历史叙述」词：同一行出现即认为是在说明已删除的事物，不算漂移
        HISTORY_WORDS = ("删除", "已删", "废弃", "历史", "早期", "旧方案", "旧实现", "旧模式",
                         "对比", "取代", "留档", "曾", "举例", "反面", "v1")
        section = ""
        for lineno, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("#"):
                section = line
                continue
            # 「已删除 / 历史 / 对比 / v1」小节里提到旧名字是合法的叙述
            if any(word in section for word in
                   ("删除", "废弃", "历史", "对比", "v1", "旧")):
                continue
            if any(word in line for word in HISTORY_WORDS):
                continue
            for match in ROUTE_RE.finditer(line):
                route = match.group(0).rstrip("/")
                base = route.split("?")[0]
                if base.startswith("/api/v1"):      # OpenViking 官方接口
                    continue
                if not any(base == r or base.startswith(r + "/") or r.startswith(base + "/")
                           for r in routes):
                    findings[rel]["路由"].add(f"{base} (L{lineno})")
            for match in SRC_RE.finditer(line):
                target = match.group(0)
                if not (ROOT / target).exists():
                    findings[rel]["源文件"].add(f"{target} (L{lineno})")
            for match in WEB_RE.finditer(line):
                target = match.group(0)
                if not (ROOT / target).exists():
                    findings[rel]["前端文件"].add(f"{target} (L{lineno})")
            for match in TABLE_RE.finditer(line):
                name = match.group(1)
                if name not in tables:
                    findings[rel]["数据库表"].add(f"{name} (L{lineno})")
            for legacy in LEGACY_TABLES:
                # `messages` 也出现在 Anthropic 的 /v1/messages 里，按词边界 + 排除协议名
                if re.search(rf"(?<![\w/\-]){legacy}(?![\w/\-])", line) \
                        and "/v1/messages" not in line and "anthropic" not in line.lower():
                    findings[rel]["已删除的表"].add(f"{legacy} (L{lineno})")
            for match in DIR_RE.finditer(line):
                name = match.group(0).rsplit("/", 1)[-1]
                if name in ("team-memory", "products", "tenants", "messages"):
                    findings[rel]["OV 目录"].add(f"{match.group(0)} (L{lineno})")

    if not findings:
        print("没有发现文档里提到但代码里不存在的东西。")
        return 0

    total = 0
    allowed = 0
    for rel in sorted(findings):
        allowed_items: list[str] = []
        actionable: dict[str, list[str]] = {}
        for kind, items in findings[rel].items():
            for item in sorted(items):
                if (rel, item) in ALLOWLIST:
                    allowed_items.append(f"{item} ← {ALLOWLIST[(rel, item)]}")
                else:
                    actionable.setdefault(kind, []).append(item)
        if not actionable:
            if allowed_items:
                print(f"\n{rel}\n  [已豁免] {len(allowed_items)} 项")
                for item in allowed_items:
                    print(f"    - {item}")
                allowed += len(allowed_items)
            continue
        print(f"\n{rel}")
        for kind in ("路由", "源文件", "前端文件", "数据库表", "已删除的表", "OV 目录"):
            items = actionable.get(kind, [])
            if not items:
                continue
            total += len(items)
            print(f"  [{kind}] {len(items)} 项")
            for item in items[:40]:
                print(f"    - {item}")
            if len(items) > 40:
                print(f"    … 另有 {len(items) - 40} 项")
            if detail:
                for item in items:
                    _show_context(ROOT / rel, item)
    if allowed:
        print(f"\n（另有 {allowed} 处已豁免的历史引用，见 ALLOWLIST）")
    print(f"\n合计 {total} 处需要处理的漂移。")
    return 1 if total else 0


def _show_context(path: Path, needle: str) -> None:
    for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if needle in line:
            print(f"      {path.name}:{lineno}: {line.strip()[:110]}")
            break


def main() -> int:
    parser = argparse.ArgumentParser(description="文档与代码一致性扫描")
    parser.add_argument("--detail", action="store_true", help="显示每处引用的原文行")
    args = parser.parse_args()
    return _scan(args.detail)


if __name__ == "__main__":
    raise SystemExit(main())
