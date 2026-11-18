"""运行时路径的唯一来源：根、数据、前端、备份都在这里算。

模块里不要再写 `Path(__file__).parent`，否则一搬家就全歪。
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 数据目录可被平台覆盖：容器部署时挂载点不一定叫 /app/data，
# 用 OV_DATA_DIR 指到实际挂载点即可（SQLite、审计日志、备份都跟着走）。
DATA = Path(os.environ.get("OV_DATA_DIR") or (ROOT / "data")).expanduser()
WEB = ROOT / "web"
BACKUPS = DATA / "backups"
VERSION_FILE = ROOT / "VERSION"

__all__ = ["ROOT", "DATA", "WEB", "BACKUPS", "VERSION_FILE"]
