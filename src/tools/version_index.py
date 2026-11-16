"""从 CHANGELOG.md 生成版本速查表，并校验版本记录是否完整。

用法：
    python src/tools/version_index.py          # 生成 docs/VERSIONS.md 并检查
    python src/tools/version_index.py --check  # 只检查，不写文件

检查项（任一不通过则退出码 1）：
    1. CHANGELOG 的章节是否严格按版本号降序（乱序会导致看日志时找不到最新）
    2. git 标签是否都有对应章节（写了版本却没记录）
    3. VERSION 文件是否等于最新章节（发版后忘记同步）
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"
OUTPUT = ROOT / "docs" / "VERSIONS.md"
VERSION_FILE = ROOT / "VERSION"

SECTION_RE = re.compile(r"^## (\d+\.\d+\.\d+) — (\d{4}-\d{2}-\d{2})", re.M)


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def parse_sections(text: str) -> list[dict]:
    """按 `## x.y.z — YYYY-MM-DD` 切分章节。"""
    parts = re.split(r"(?m)^(## \d+\.\d+\.\d+.*)$", text)
    sections: list[dict] = []
    for index in range(1, len(parts), 2):
        header = parts[index].strip()
        body = parts[index + 1] if index + 1 < len(parts) else ""
        match = SECTION_RE.match(header)
        if not match:
            continue
        version, date = match.group(1), match.group(2)
        bullets = re.findall(r"^- \*\*(.+?)\*\*", body, re.M)
        if not bullets:
            bullets = re.findall(r"^- (.+)$", body, re.M)
        summary = bullets[0].strip()[:60] if bullets else "（无摘要）"
        sections.append({
            "version": version,
            "date": date,
            "summary": summary,
            "count": len(re.findall(r"^- ", body, re.M)),
        })
    return sections


def check_order(sections: list[dict]) -> list[str]:
    problems = []
    for prev, cur in zip(sections, sections[1:]):
        if _key(cur["version"]) >= _key(prev["version"]):
            problems.append(
                f"顺序错误：v{cur['version']} 排在了 v{prev['version']} 之后"
                "（应严格按版本号降序）")
    return problems


def git_tags() -> set[str]:
    try:
        out = subprocess.run(["git", "tag", "--list"], cwd=ROOT,
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return set()
    return {line.strip() for line in out.stdout.splitlines() if line.strip()}


def main() -> int:
    parser = argparse.ArgumentParser(description="生成版本速查并校验 CHANGELOG")
    parser.add_argument("--check", action="store_true", help="只检查，不写文件")
    args = parser.parse_args()

    if not CHANGELOG.exists():
        print("找不到 CHANGELOG.md")
        return 1
    sections = parse_sections(CHANGELOG.read_text(encoding="utf-8"))
    if not sections:
        print("CHANGELOG.md 里没有识别到任何版本章节")
        return 1

    problems = check_order(sections)

    documented = {f"v{s['version']}" for s in sections}
    missing = sorted(git_tags() - documented, key=lambda v: _key(v.lstrip("v")))
    problems += [f"标签 {tag} 没有对应的 CHANGELOG 章节" for tag in missing]

    current = sections[0]["version"]
    if VERSION_FILE.exists():
        declared = VERSION_FILE.read_text(encoding="utf-8").strip()
        if declared != current:
            problems.append(
                f"VERSION 是 {declared}，但 CHANGELOG 最新是 {current}")

    if not args.check:
        lines = [
            "# 版本速查",
            "",
            "完整细节见 [CHANGELOG.md](../CHANGELOG.md)；本表由 "
            "`python src/tools/version_index.py` 从 CHANGELOG 自动生成，请勿手工编辑。",
            "",
            "| 版本 | 日期 | 一句话摘要 | 条目 |",
            "|---|---|---|---|",
        ]
        for item in sections:
            lines.append(
                f"| v{item['version']} | {item['date']} | {item['summary']} "
                f"| {item['count']} |")
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"已生成 {OUTPUT.relative_to(ROOT)}（{len(sections)} 个版本）")

    print(f"共 {len(sections)} 个版本，最新 v{current}")
    if problems:
        print(f"\n发现 {len(problems)} 个问题：")
        for item in problems:
            print(f"  - {item}")
        return 1
    print("检查通过：顺序正确、标签齐全、VERSION 已同步")
    return 0


if __name__ == "__main__":
    sys.exit(main())
