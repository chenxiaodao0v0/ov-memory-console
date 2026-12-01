"""扫描页面样式表的同名类冲突。

同一个类名被两个页面样式表定义，或一个类名同时承担「容器」和「控件」两种角色时，
样式会互相污染。真踩过三次：

  · `.mem-row`       记忆库的 div 行（flex） vs 项目详情的 `<tr>` 行
  · `.member-picker` 团队页的 grid vs 项目表单的列表
  · `.compose-pick`  案例分享左栏容器 vs 我新加的单选按钮外层（30px 宽）

最后那次把整个左栏压成 30px，页面直接乱版。本脚本按类名归集各页面样式表里
「主题选择器上的类」，同名类出现在**两个以上页面文件**时报告（共享工具类在白名单里）。

用法：`python scripts/check_css_scopes.py`（退出码 1 = 有冲突）
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
# 只查页面级样式表；app.css 等全局表天然共享，不参与
PAGE_GLOB = "pages-*.css"
EXTRA_FILES = ("memory.css",)

# 跨页面共享的通用类（布局/状态/工具），允许出现在多个页面样式表
SHARED = {
    "btn", "input", "hint", "panel", "row", "chip", "field", "field-label",
    "select-sm", "md-body", "meta-label", "pager-btn", "pager-info",
    "distill-badge", "empty", "notice", "grow",
    # 抽屉是跨页面共用组件（pages-compose.css 定义基类，其他页只加宽度/状态修饰）
    "cmp-drawer-panel", "is-team", "is-preview", "panel-head", "panel-title", "panel-note",
    # 状态类：由 JS 动态加，天然跨页面
    "is-active", "is-current", "is-empty", "is-err", "is-ok", "is-on", "is-off",
    "is-running", "is-picked", "is-missing", "is-divergence", "is-duplicate",
    "is-done", "is-failed", "is-openable", "is-flash", "is-idle", "is-preview",
    "is-none", "is-picked", "is-rewritten", "is-clickable", "is-loading",
}


def _strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def _class_names(css: str) -> set[str]:
    """取每条规则「主题选择器」上的类名（`.a .b:hover` 只算 .b）。"""
    names: set[str] = set()
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        for selector in match.group(1).split(","):
            subject = selector.partition(":")[0].strip().split()
            if not subject:
                continue
            # 去掉 [hidden] 这类状态/属性选择器再取类名
            tail = re.sub(r"\[[^\]]*\]", "", subject[-1])
            names.update(re.findall(r"\.([a-zA-Z][a-zA-Z0-9_-]*)", tail))
    return names


def main() -> int:
    files = sorted(WEB.glob(PAGE_GLOB)) + [WEB / name for name in EXTRA_FILES
                                           if (WEB / name).exists()]
    seen: dict[str, set[str]] = defaultdict(set)
    for path in files:
        if not path.exists():
            continue
        for name in _class_names(_strip_comments(path.read_text(encoding="utf-8"))):
            seen[name].add(path.name)

    conflicts = {name: where for name, where in seen.items()
                 if len(where) > 1 and name not in SHARED}
    if not conflicts:
        print(f"检查 {len(files)} 个页面样式表：没有跨文件同名类冲突")
        return 0

    print(f"发现 {len(conflicts)} 个类名被多个页面样式表定义（会互相污染）：")
    for name, where in sorted(conflicts.items()):
        print(f"  .{name}: {', '.join(sorted(where))}")
    print("\n处理方式：改名（加页面前缀），或如果是通用类，加进脚本里的 SHARED 白名单。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
