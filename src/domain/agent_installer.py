"""记忆代理桌面端的安装包：定位最新产物、读版本。

安装包由 `app/` 下的 electron-builder 构建到 `app/dist/`。
控制台只做「找到最新的那个 exe 并让人下载」，不参与构建。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

# 控制台根目录（src/domain/ 往上两级）
ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_INSTALLER_DIR = ROOT / "app" / "dist"
# 平台部署时构建产物不进镜像（git checkout 里没有 app/dist），
# 安装包放在已挂载的 PVC 的 installers/ 子目录里。
PVC_INSTALLER_DIR = ROOT / "data" / "installers"
# 允许环境变量覆盖（部署时安装包可能放在别处）
INSTALLER_DIR_ENV = "OV_AGENT_INSTALLER_DIR"
# 下载地址：不经过 /api 鉴权（浏览器直接点链接下载，带不了自定义头）
DOWNLOAD_PATH = "/download/memory-agent.exe"


def installer_dir() -> Path:
    """安装包目录：环境变量 > PVC 里的 installers/ > 本地 app/dist。

    平台部署优先找 PVC（/app/data/installers）——把 exe 传进 PVC 即可提供下载，
    不用改 deployment 的 volume 挂载。本地开发仍用 app/dist。
    """
    override = os.environ.get(INSTALLER_DIR_ENV, "").strip()
    if override:
        return Path(override)
    # PVC 目录存在且确实有 exe 才用它；空目录时回退本地 app/dist，
    # 免得本地开发因为误建 data/installers 空目录却找不到构建产物。
    if PVC_INSTALLER_DIR.is_dir() and any(_is_installer(p) for p in PVC_INSTALLER_DIR.iterdir()):
        return PVC_INSTALLER_DIR
    return DEFAULT_INSTALLER_DIR


def _is_installer(path: Path) -> bool:
    name = path.name.lower()
    return (path.is_file() and name.endswith(".exe")
            and not name.endswith(".blockmap") and path.stat().st_size > 0)


def latest_installer(directory: Path | None = None) -> Path | None:
    """按修改时间取最新的安装包；没有就返回 None。"""
    folder = Path(directory) if directory is not None else installer_dir()
    if not folder.is_dir():
        return None
    candidates = [item for item in folder.iterdir() if _is_installer(item)]
    if not candidates:
        return None
    return max(candidates, key=lambda item: item.stat().st_mtime)


def version_from_name(name: str) -> str:
    """从文件名里取版本号，如 ov-memory-agent-0.2.6-x64.exe → 0.2.6。"""
    found = re.search(r"(\d+\.\d+\.\d+)", name)
    return found.group(1) if found else ""


def installer_info(path: Path | None = None) -> dict[str, Any]:
    """给前端用的安装包信息（没有产物时 available=False）。"""
    target = Path(path) if path is not None else latest_installer()
    if target is None or not target.is_file():
        return {"available": False, "download_path": DOWNLOAD_PATH}
    stat = target.stat()
    return {
        "available": True,
        "name": target.name,
        "version": version_from_name(target.name),
        "size": stat.st_size,
        "size_mb": round(stat.st_size / (1024 * 1024), 1),
        "mtime": stat.st_mtime,
        "download_path": DOWNLOAD_PATH,
    }
