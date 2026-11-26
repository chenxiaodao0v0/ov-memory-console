"""给已废弃/已被取代的文档加显式标注，避免它们污染大模型上下文。

做法：在每个文档的标题行下面插入一段固定的警示块，指向现行方案。
幂等：已经标注过的不会重复插入。

    python scripts/mark_stale_docs.py --dry-run
    python scripts/mark_stale_docs.py
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"

MARKER = "⚠️ **已废弃"

# 文件名 -> (废弃原因, 替代文档)
STALE = {
    "DESIGN-project-memory-engine.md": (
        "一期「租户记忆归集」设计。归集目录是 `viking://resources/tenants/`，"
        "该目录已于 2026-11-26 删除",
        "DESIGN-project-memory-v2.md",
    ),
    "IMPL-project-memory-engine.md": (
        "一期「租户记忆归集」实现方案，落点 `resources/tenants/` 已废弃",
        "DESIGN-project-memory-v2.md",
    ),
    "DESIGN-tenant-memory-phase2.md": (
        "二期「规则引擎」设计，核心是「客户×产品二维网格」分类，已被 v2 的"
        "「项目为主角、客户/产品降为标签」取代",
        "DESIGN-project-memory-v2.md",
    ),
    "IMPL-tenant-memory-phase2.md": (
        "二期「规则引擎」实现，落点与分类模型均已被 v2 取代",
        "DESIGN-project-memory-v2.md",
    ),
    "DESIGN-tenant-rule-acl.md": (
        "「规则 = 空间」+ 客户×产品二维分类。分类模型已被 v2 推翻；"
        "其中 ACL 机制（先锁门再搬东西、restricted 语义）仍然有效，已并入 v2",
        "DESIGN-project-memory-v2.md",
    ),
    "DESIGN-jev-rule-engine.md": (
        "曾计划用 Jev 做语义匹配。实测该 4B CPU 模型无法区分同客户的相似项目"
        "（星巴克两张卡 0/9）、Noul 输出饱和、给全文反而降低精确率，已放弃",
        "EXPERIMENT-benchmark-20261126.md",
    ),
    "EXPERIMENT-attribution.md": (
        "租户维度的对照实验，当时结论是「Jev 能提升匹配质量」。"
        "后续在项目维度重测后该结论被推翻（生成式大模型 100%，Jev 42%）",
        "EXPERIMENT-benchmark-20261126.md",
    ),
}

# 只加提示、不判废弃的文档
NOTES = {
    "CODE-MAP.md": (
        "📌 **版本提示**：本页按 0.20.0 整理，当前代码已到 0.25.x，"
        "模块清单可能滞后。如有出入以源码为准。"
    ),
}


def banner(reason: str, replacement: str) -> str:
    return (
        f"> {MARKER}（2026-11-26）**：{reason}。\n"
        f"> 现行方案见 [{replacement}](./{replacement})。\n"
        f"> 本文仅作历史留档，**不要作为实现依据**。\n"
    )


def insert_after_title(text: str, block: str) -> str:
    """插到一级标题之后；没有标题就放最前面。"""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("# "):
            head = lines[:index + 1]
            rest = lines[index + 1:]
            # 跳过紧随其后的空行，保持整洁
            while rest and not rest[0].strip():
                rest.pop(0)
            return "\n".join([*head, "", block.rstrip(), "", *rest]) + "\n"
    return block + "\n" + text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    changed = 0
    for name, (reason, replacement) in STALE.items():
        path = DOCS / name
        if not path.exists():
            print(f"  [跳过] 不存在：{name}")
            continue
        text = path.read_text(encoding="utf-8")
        if MARKER in text:
            print(f"  [已标注] {name}")
            continue
        if not (DOCS / replacement).exists():
            print(f"  [跳过] 替代文档不存在：{replacement}")
            continue
        if args.dry_run:
            print(f"  [将标注] {name}  ← {reason[:40]}")
            changed += 1
            continue
        path.write_text(insert_after_title(text, banner(reason, replacement)),
                        encoding="utf-8")
        print(f"  [已标注] {name}")
        changed += 1

    for name, note in NOTES.items():
        path = DOCS / name
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        if "📌 **版本提示**" in text:
            print(f"  [已提示] {name}")
            continue
        if args.dry_run:
            print(f"  [将提示] {name}")
            changed += 1
            continue
        path.write_text(insert_after_title(text, note), encoding="utf-8")
        print(f"  [已提示] {name}")
        changed += 1

    print(f"\n{'待处理' if args.dry_run else '已处理'} {changed} 个文档")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
