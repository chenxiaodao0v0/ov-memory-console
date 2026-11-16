"""运行时路径的唯一来源：根、数据、前端、备份都在这里算。

模块里不要再写 `Path(__file__).parent`，否则一搬家就全歪。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
WEB = ROOT / "web"
BACKUPS = DATA / "backups"
VERSION_FILE = ROOT / "VERSION"

__all__ = ["ROOT", "DATA", "WEB", "BACKUPS", "VERSION_FILE"]
