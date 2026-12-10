"""记忆代理桌面端的安装包：定位最新产物、读版本。

安装包由 `app/` 下的 electron-builder 构建到 `app/dist/`。
控制台只做「找到最新的那个 exe 并让人下载」，不参与构建。
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

log = logging.getLogger("ov.installer")

# 控制台根目录（src/domain/ 往上两级）
ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_INSTALLER_DIR = ROOT / "app" / "dist"
# 平台 CI 的 Dockerfile 只 COPY app.py/VERSION/src/web/config/scripts 这几项，
# 不含 app/ 目录整体。安装包放进 web/installers/ 会被 `COPY web ./web` 带进镜像，
# 落到 /app/web/installers/。
WEB_INSTALLER_DIR = ROOT / "web" / "installers"
# 本地开发/自建镜像用 app/installers（仓库里也放一份，供自定义 Dockerfile 使用）。
BUNDLED_INSTALLER_DIR = ROOT / "app" / "installers"
# 也兼容挂载的 PVC 目录
PVC_INSTALLER_DIR = ROOT / "data" / "installers"
# 允许环境变量覆盖（部署时安装包可能放在别处）
INSTALLER_DIR_ENV = "OV_AGENT_INSTALLER_DIR"
# 所有可能的安装目录（下载时按文件名扫全部、列出时聚合去重）
ALL_INSTALLER_DIRS = (WEB_INSTALLER_DIR, BUNDLED_INSTALLER_DIR,
                      PVC_INSTALLER_DIR, DEFAULT_INSTALLER_DIR)
# 下载地址：不经过 /api 鉴权（浏览器直接点链接下载，带不了自定义头）
DOWNLOAD_PATH = "/download/memory-agent.exe"


def installer_dir() -> Path:
    """安装包目录：环境变量 > 镜像内置的 app/installers > PVC data/installers > 本地 app/dist。

    镜像内置目录（app/installers）里的 exe 随代码进 git、由 CI 的 COPY . /app 带进镜像，
    平台部署不需要进容器传文件。本地开发仍用 app/dist。
    """
    override = os.environ.get(INSTALLER_DIR_ENV, "").strip()
    if override:
        return Path(override)
    for candidate in (WEB_INSTALLER_DIR, BUNDLED_INSTALLER_DIR, PVC_INSTALLER_DIR):
        if candidate.is_dir() and any(_is_installer(p) for p in candidate.iterdir()):
            return candidate
    # 诊断：部署后从日志能直接看出查了哪些目录、为什么判为没有安装包。
    log.warning("未找到安装包，依次检查: %s(exists=%s), %s(exists=%s), %s(exists=%s); "
                "若镜像里应有 exe，请确认 CI checkout 的 commit 含 app/installers/ 且 Dockerfile 执行了 COPY . /app",
                BUNDLED_INSTALLER_DIR, BUNDLED_INSTALLER_DIR.is_dir(),
                PVC_INSTALLER_DIR, PVC_INSTALLER_DIR.is_dir(),
                DEFAULT_INSTALLER_DIR, DEFAULT_INSTALLER_DIR.is_dir())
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


def platform_installers() -> dict[str, Any]:
    """按平台列出所有可用安装包，供记忆代理页显示多个下载按钮。

    平台判定按文件名后缀与关键字：
      windows  → ov-memory-agent-*-x64.exe / *-portable.exe
      mac-intel → ov-memory-agent-*-x64.dmg
      mac-arm   → ov-memory-agent-*-arm64.dmg
    """
    out: dict[str, Any] = {"available": False, "items": []}
    # 扫描所有可能的安装目录（不能只用 installer_dir 选出的那个：
    # 本地 app/dist 有 exe 时它会忽略 web/installers 里的 dmg）。
    override = os.environ.get(INSTALLER_DIR_ENV, "").strip()
    folders = ([Path(override)] if override else ALL_INSTALLER_DIRS)
    seen: set[str] = set()
    for folder in folders:
        if not folder.is_dir():
            continue
        for item in folder.iterdir():
            if not item.is_file() or item.stat().st_size == 0 or item.name in seen:
                continue
            name = item.name
            lower = name.lower()
            platform = ""
            if lower.endswith(".exe") and not lower.endswith(".blockmap"):
                platform = "windows"
            elif lower.endswith(".dmg"):
                platform = "mac-arm" if "arm64" in lower else "mac-intel"
            elif lower.endswith(".zip") and "mac" in lower:
                platform = "mac-intel"
            if not platform:
                continue
            seen.add(name)
            stat = item.stat()
            out["items"].append({
                "platform": platform,
                "name": name,
                "version": version_from_name(name),
                "size_mb": round(stat.st_size / (1024 * 1024), 1),
                "mtime": stat.st_mtime,
                "download_path": f"/download/{name}",
            })
    # 每个平台只保留最新版本，避免旧版本堆积出多个下载按钮
    best: dict[str, dict[str, Any]] = {}
    for item in out["items"]:
        prev = best.get(item["platform"])
        if prev is None or (item["version"], item["mtime"]) > (prev["version"], prev["mtime"]):
            best[item["platform"]] = item
    out["items"] = sorted(best.values(), key=lambda x: x["platform"])
    out["available"] = bool(out["items"])
    out["versions"] = sorted({i["version"] for i in out["items"] if i["version"]}, reverse=True)
    return out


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
