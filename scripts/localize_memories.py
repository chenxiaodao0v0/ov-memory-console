"""把项目/收件箱里英文标题的记忆副本中文化。

    python scripts/localize_memories.py --dry-run                 # 只看哪些需要翻
    python scripts/localize_memories.py --apply                   # 真翻并重写
    python scripts/localize_memories.py --apply --project sbux-course-fix
    python scripts/localize_memories.py --apply --inbox           # 只处理收件箱

做三件事：
    1. 给英文标题的记忆生成中文标题 + 一句话摘要
    2. 副本头部写入 zh_title / zh_summary 字段
    3. 文件名改成中文（`alice-星巴克课程数据可见性问题修复.md`），正文前面加中文导读块

正文本身不改 —— 翻译只为了让人能扫一眼索引，不动原始事实。
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.compose import vlm_settings                              # noqa: E402
from src.domain.tenantmem.collector import (                             # noqa: E402
    _write_with_retry, parse_header,
)
from src.domain.tenantmem.localize import (                              # noqa: E402
    chinese_block, needs_translation, translate,
)
from src.domain.tenantmem.projects import (                              # noqa: E402
    INBOX_NAME, MEMORY_SUBDIR, PROJECTS_ROOT, project_uri,
)


def _slug(name: str, limit: int = 50) -> str:
    keep = "".join(ch for ch in name if ch.isalnum() or ch in "-_ ")
    return (keep.strip().replace(" ", "-") or "untitled")[:limit]


def _memory_files(client: OVClient, key: str, folder: str) -> list[str]:
    try:
        nodes = client.list_tree(key, folder)
    except OVError:
        return []
    return [str(n.get("rel_path") or n.get("name") or "").strip("/")
            for n in nodes
            if isinstance(n, dict) and not n.get("isDir")
            and str(n.get("rel_path") or n.get("name") or "").endswith(".md")]


def _folders(client: OVClient, key: str, project_id: str, include_inbox: bool) -> list[str]:
    out: list[str] = []
    if project_id:
        out.append(project_uri(project_id, MEMORY_SUBDIR))
    if include_inbox:
        base = f"{PROJECTS_ROOT}/{INBOX_NAME}"
        for node in client.list_tree(key, base):
            if isinstance(node, dict) and node.get("isDir"):
                name = str(node.get("rel_path") or node.get("name") or "").strip("/")
                if name and "/" not in name:
                    out.append(f"{base}/{name}")
    return out


def _strip_zh_block(body: str) -> str:
    """去掉上一轮加的中文导读块，避免重复叠加。"""
    marker = "（以下为原文，未改动）"
    index = body.find(marker)
    if index < 0:
        return body
    after = body[index + len(marker):]
    return after.lstrip("\n")


def process(client: OVClient, key: str, folder: str, settings: dict,
            apply: bool, cache: dict) -> int:
    changed = 0
    for name in _memory_files(client, key, folder):
        uri = f"{folder}/{name}"
        try:
            text = client.read_uri(key, uri)
        except OVError:
            continue
        meta = parse_header(text)
        if meta.get("zh_title"):
            continue                                   # 已中文化，跳过
        body = text
        if body.startswith("<!-- memory-meta"):
            end = body.find("-->")
            body = body[end + 3:].lstrip("\n")
        first_lines = "\n".join(body.splitlines()[:12])
        title = ""
        for line in body.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
        summary = ""
        for line in body.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith(("#", ">", "<!--", "-", "|", "{")):
                summary = stripped
                break
        if not needs_translation(title or name, summary):
            continue
        print(f"  需要翻译: {name}")
        print(f"    英文标题: {title or '(无)'}")
        if not apply:
            changed += 1
            continue
        pair = translate(title or name, summary, first_lines, settings, cache)
        if pair is None:
            print("    翻译失败，跳过")
            continue
        zh_title, zh_summary = pair
        new_name = f"{name.split('-')[0]}-{_slug(zh_title)}.md"
        new_uri = f"{folder}/{new_name}"
        header = text[:text.find("-->") + 3]
        # 头部补两个字段，供控制台展示
        header = header.replace(
            "-->", f"zh_title: {zh_title}\nzh_summary: {zh_summary}\n"
                   f"title_en: {title}\n-->")
        new_text = f"{header}\n\n{chinese_block(zh_title, zh_summary)}{body.lstrip()}"
        try:
            _write_with_retry(client, key, new_uri, new_text)
            if new_uri != uri:
                client.delete_path(key, uri, recursive=False)
            print(f"    → {new_name}")
            print(f"       {zh_summary}")
            changed += 1
        except OVError as exc:
            print(f"    写入失败 {exc.status} {exc.message}")
    return changed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default="", help="项目 ID；留空则只处理 --inbox")
    parser.add_argument("--inbox", action="store_true", help="同时处理收件箱")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="默认行为，显式声明用")
    args = parser.parse_args()

    if not args.project and not args.inbox:
        print("至少指定 --project 或 --inbox")
        return 1

    client = OVClient(load_config())
    key, _ = client.admin_key()
    settings = vlm_settings()
    if not settings.get("api_key"):
        print("没有可用的模型通道（vlm_settings 缺 api_key）")
        return 2

    folders = _folders(client, key, args.project, args.inbox)
    if not folders:
        print("没有找到要处理的目录")
        return 1
    cache: dict = {}
    total = 0
    for folder in folders:
        print(f"\n=== {folder} ===")
        total += process(client, key, folder, settings, args.apply, cache)
    print(f"\n{'已处理' if args.apply else '待处理'} {total} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
