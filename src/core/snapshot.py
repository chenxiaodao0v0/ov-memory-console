"""提炼前的删除保护：把本轮范围内的记忆正文存一份到本地。

为什么需要：compile 的删除不可逆——OpenViking 没有版本历史接口（实测
`/content/history` 等路径全 404），模型一旦判错删了文件就找不回来。
实际出现过「改写 8 篇 + 删除 3 篇 + 新增 0 篇」，虽然内容看起来并入了
存活文档，但无法逐条验证原子事实是否都有归宿。

机制：提炼前把范围内文件读一遍存到本地（并发，几百篇约 1-2 秒），
完成后若本轮没有删除就自动清掉，有删除则保留供人工恢复。
"""

from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from src.paths import BACKUPS
from src.core.ovclient import OVClient, OVError

BACKUP_ROOT = BACKUPS / "predistill"
# 并发读取数：读一次约 29ms，串行 300 篇要 9 秒，并发后约 1 秒
SNAPSHOT_WORKERS = 8


def _safe_name(uri: str) -> str:
    name = uri.split("/")[-1] or "unnamed"
    return re.sub(r"[\\/:*?\"<>|]", "_", name)[:120]


def take(client: OVClient, user: str, category: str,
         uris: list[str]) -> dict[str, Any]:
    """把给定 URI 的原文保存到本地，返回快照元信息。

    存原始内容（含 MEMORY_FIELDS），恢复时可直接写回。
    """
    snap_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    dest = BACKUP_ROOT / snap_id
    dest.mkdir(parents=True, exist_ok=True)
    key = client.user_key(user)

    def save(uri: str) -> tuple[str, bool]:
        try:
            text = client.read_uri(key, uri, raw=True)
        except OVError:
            return uri, False
        # 用扁平文件名 + 索引记录原 URI，避免重建目录层级
        (dest / _safe_name(uri)).write_text(text, encoding="utf-8")
        return uri, True

    with ThreadPoolExecutor(max_workers=SNAPSHOT_WORKERS) as pool:
        results = list(pool.map(save, uris))

    saved = [uri for uri, ok in results if ok]
    failed = [uri for uri, ok in results if not ok]
    index = {"user": user, "category": category, "snapshot": snap_id,
             "taken_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "saved": saved, "failed": failed,
             # 原 URI → 本地文件名，恢复时据此写回
             "files": {uri: _safe_name(uri) for uri in saved}}
    (dest / "_index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"snapshot_dir": str(dest), "saved": len(saved),
            "failed": len(failed), "snapshot_id": snap_id}


def cleanup(snapshot_dir: str | None) -> bool:
    """删除快照目录。只在「本轮没有删除任何文件」时调用。"""
    if not snapshot_dir:
        return False
    path = Path(snapshot_dir)
    # 只清 BACKUP_ROOT 下的目录，避免误删传错路径
    try:
        path.resolve().relative_to(BACKUP_ROOT.resolve())
    except (ValueError, OSError):
        return False
    if not path.exists():
        return False
    shutil.rmtree(path, ignore_errors=True)
    return True


def latest_for(user: str, category: str) -> Path | None:
    """找该用户该分类最近一次保留的快照（供恢复用）。"""
    if not BACKUP_ROOT.exists():
        return None
    candidates = []
    for item in BACKUP_ROOT.iterdir():
        index = item / "_index.json"
        if not index.exists():
            continue
        try:
            meta = json.loads(index.read_text(encoding="utf-8"))
        except Exception:
            continue
        if meta.get("user") == user and meta.get("category") == category:
            candidates.append((meta.get("taken_at") or "", item))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]
