"""生成「团队记忆回流」时序图 SVG（v0.19.0 并发版）。

只依赖标准库：坐标全在脚本里算，输出 `BACKFLOW-SEQUENCE.svg`，
可以直接放进文档，也可以截图给人看。

    python docs/diagrams/gen_backflow_sequence.py
"""

from __future__ import annotations

import io
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent.parent / "BACKFLOW-SEQUENCE.svg"

W, H = 1400, 1500
MARGIN_X = 56
LANE_W = 196
LANE_GAP = 16

INK = "#1E2430"
MUTED = "#6B7280"
HAIR = "#DCD8CE"
PAPER = "#FBFAF6"

# 参与者：名字、副标题、主色
LANES = [
    ("插件", "dsh-gateway-switch", "#4C6FFF"),
    ("控制台 API", "app.py · token 校验", "#0E9F9F"),
    ("回流队列", "SQLite · team_sync", "#C08410"),
    ("调度器 + Worker", "12 线程 · 流式补位", "#7A5AF8"),
    ("OV 团队空间", "TeamRD（团队 key）", "#2E9E5B"),
    ("OV 成员空间", "alice / bob…（本人 key）", "#E4572E"),
]

TOP = 258          # 第一条泳道起始 y（留出与泳道头的空隙）
STEP = 82          # 每步垂直间距
TAIL = 1330        # 生命线结束 y

STEPS = [
    # (kind, from, to, 主标签, 副标签, style)
    # kind: call=参与者之间, self=自身处理
    ("call", 0, 1, "POST /api/team/join  +X-Console-Token", "个人 key + 团队 key 列表，登记一次", "solid"),
    ("call", 1, 4, "GET /gateway/admin/keys（root key）", "key → user_id / 名字，库里只留 sha256[:16]", "solid"),
    ("call", 1, 2, "写 teams / team_members", "明文 key 不落盘，日志零 key", "solid"),
    ("self", 3, None, "每 1800s 跑一轮 collect()", "跳过 team-sync-*/mcp-store-*；跳过 30 分钟内活跃的会话", "dash"),
    ("call", 3, 2, "enqueue（团队 × 会话 × 成员）", "status=pending，next_retry_at=0", "solid"),
    ("call", 3, 2, "claim() 唯一 token + 租约 600s", "UPDATE … WHERE status='pending' LIMIT 空闲槽位", "solid"),
    ("call", 3, 4, "读 live + history/archive_* 合并去重", "230 条里 live 只剩 20 条，所以必须合并", "solid"),
    ("self", 3, None, "created_at > watermark 切增量", "无新增 → 直接 done（幂等轮 4.1 秒全 current）", "dash"),
    ("call", 3, 5, "DELETE 上次的目标会话", "确定性 id：team-sync-<team>-<会话后缀>-<成员>", "solid"),
    ("call", 3, 5, "批量写 100/批 + 来源说明，紧接着 commit", "中间插任何动作都会让消息归档、commit 空跑", "solid"),
    ("call", 3, 5, "轮询 /api/v1/tasks/{id}（6s × 60 轮）", "≈110 秒/commit，抽出 experience / case / event…", "solid"),
    ("call", 3, 2, "finish(done, watermark=newest, task_id)", "只有成功才推进水位；失败重放整段也不叠加", "solid"),
    ("call", 1, 2, "GET /api/team/sync 读进度", "面板显示 已同步 / 完成 / 失败 / 上次时间", "solid"),
    ("call", 3, 2, "失败：attempts+1，30/60/90s 退避", "连续 5 次 → failed；租约过期也会被下一轮回收", "warn"),
]

CONSTRAINTS = [
    ("单成员并发 2", "挡抽取配额，一人不会吃满"),
    ("全局 12 + 流式补位", "谁先完成补谁，慢任务不拖整轮"),
    ("静默 30 分钟才搬", "半截对话不蒸馏成经验"),
    ("成功才推水位", "失败重试幂等，不重复提取"),
]


def lane_x(index: int) -> float:
    return MARGIN_X + LANE_W / 2 + index * (LANE_W + LANE_GAP)


def lane_left(index: int) -> float:
    return MARGIN_X + index * (LANE_W + LANE_GAP)


def badge(x: float, y: float, number: int, color: str) -> str:
    return (
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="11" fill="{color}" fill-opacity="0.12"/>'
        f'<text x="{x:.1f}" y="{y + 4:.1f}" text-anchor="middle" font-size="11.5" '
        f'font-weight="700" fill="{color}">{number}</text>'
    )


def arrow_head(x: float, y: float, direction: int, color: str) -> str:
    tip = x
    base = x - direction * 9
    return (
        f'<path d="M{tip:.1f},{y:.1f} L{base:.1f},{y - 4.2:.1f} L{base:.1f},{y + 4.2:.1f} Z" '
        f'fill="{color}"/>'
    )


def build() -> str:
    out: list[str] = []
    out.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" font-family="Segoe UI, Microsoft YaHei, Helvetica, Arial, sans-serif">'
    )
    out.append(f'<rect width="{W}" height="{H}" fill="{PAPER}"/>')
    # 细网格，给纸面一点结构感
    for gy in range(120, H, 26):
        out.append(f'<line x1="0" y1="{gy}" x2="{W}" y2="{gy}" stroke="#EFEBE1" stroke-width="1"/>')

    # 标题
    out.append(f'<text x="{MARGIN_X}" y="76" font-size="30" font-weight="700" fill="{INK}">'
               '团队记忆回流 · 一条会话怎么进到每个人的记忆里</text>')
    out.append(f'<text x="{MARGIN_X}" y="108" font-size="15" fill="{MUTED}">'
               'dsh-gateway-switch + ov-memory-console v0.19.0 · 并发版 · 序号与正文步骤一致</text>')

    # 泳道头
    for idx, (name, sub, color) in enumerate(LANES):
        x = lane_left(idx)
        out.append(
            f'<rect x="{x:.1f}" y="132" width="{LANE_W}" height="74" rx="14" '
            f'fill="#FFFFFF" stroke="{color}" stroke-opacity="0.35"/>'
        )
        out.append(f'<rect x="{x:.1f}" y="132" width="5" height="74" rx="2.5" fill="{color}"/>')
        out.append(
            f'<text x="{x + 18:.1f}" y="163" font-size="15.5" font-weight="700" fill="{INK}">'
            f'{escape(name)}</text>'
        )
        out.append(
            f'<text x="{x + 18:.1f}" y="187" font-size="11.5" fill="{MUTED}">{escape(sub)}</text>'
        )

    # 生命线
    for idx in range(len(LANES)):
        x = lane_x(idx)
        out.append(
            f'<line x1="{x:.1f}" y1="212" x2="{x:.1f}" y2="{TAIL}" stroke="{HAIR}" '
            'stroke-width="1.6" stroke-dasharray="5 7"/>'
        )

    for step_no, (kind, src, dst, label, sub, style) in enumerate(STEPS, start=1):
        y = TOP + (step_no - 1) * STEP
        color = INK if style == "solid" else ("#B45309" if style == "warn" else MUTED)
        dash = ' stroke-dasharray="7 6"' if style in ("dash", "warn") else ""
        x_src = lane_x(src)

        if kind == "call":
            x_dst = lane_x(dst)
            direction = 1 if x_dst > x_src else -1
            left = min(x_src, x_dst)
            right = max(x_src, x_dst)
            out.append(
                f'<line x1="{left:.1f}" y1="{y:.1f}" x2="{right - direction * 9:.1f}" y2="{y:.1f}" '
                f'stroke="{color}" stroke-width="1.9"{dash}/>'
            )
            out.append(arrow_head(right, y, direction, color))
            # 激活条：目标端参与者在处理
            out.append(
                f'<rect x="{x_dst - 7:.1f}" y="{y - 26:.1f}" width="14" height="46" rx="4" '
                f'fill="{LANES[dst][2]}" fill-opacity="0.10"/>'
            )
            out.append(badge(left - 4, y - 30, step_no, LANES[src][2]))
            out.append(
                f'<text x="{left + 20:.1f}" y="{y - 13:.1f}" font-size="13.4" font-weight="600" '
                f'fill="{INK}">{escape(label)}</text>'
            )
        else:
            # 自身处理：右侧折返的小环
            x0 = x_src + 12
            x1 = x_src + 96
            out.append(
                f'<path d="M{x0:.1f},{y:.1f} H{x1:.1f} V{y + 26:.1f} H{x0:.1f}" fill="none" '
                f'stroke="{color}" stroke-width="1.6"{dash}/>'
            )
            out.append(arrow_head(x0, y + 26, -1, color))
            out.append(badge(x0 - 6, y - 12, step_no, LANES[src][2]))
            out.append(
                f'<text x="{x0 + 18:.1f}" y="{y - 8:.1f}" font-size="13.4" font-weight="600" '
                f'fill="{INK}">{escape(label)}</text>'
            )

        if kind == "call":
            sub_x, sub_y = lane_left(min(src, dst)) + 18, y + 30
        else:
            # 自身处理的说明放在折返线下方，避免压线
            sub_x, sub_y = x_src + 30, y + 48
        out.append(
            f'<text x="{sub_x:.1f}" y="{sub_y:.1f}" font-size="11.4" fill="{MUTED}">'
            f'{escape(sub)}</text>'
        )

    # 底部约束条
    band_y = 1362
    out.append(
        f'<rect x="{MARGIN_X}" y="{band_y}" width="{W - 2 * MARGIN_X}" height="96" rx="16" '
        'fill="#FFFFFF" stroke="#E6E1D5"/>'
    )
    out.append(
        f'<text x="{MARGIN_X + 24}" y="{band_y + 30}" font-size="13" font-weight="700" '
        f'fill="{MUTED}">四条硬约束（决定了吞吐与质量）</text>'
    )
    col_w = (W - 2 * MARGIN_X - 48) / 4
    for i, (title, note) in enumerate(CONSTRAINTS):
        cx = MARGIN_X + 24 + i * col_w
        out.append(f'<circle cx="{cx + 4:.1f}" cy="{band_y + 56:.1f}" r="3.4" fill="{LANES[3][2]}"/>')
        out.append(
            f'<text x="{cx + 16:.1f}" y="{band_y + 60:.1f}" font-size="12.6" font-weight="600" '
            f'fill="{INK}">{escape(title)}</text>'
        )
        out.append(
            f'<text x="{cx + 16:.1f}" y="{band_y + 80:.1f}" font-size="11.2" fill="{MUTED}">'
            f'{escape(note)}</text>'
        )

    out.append(
        f'<text x="{MARGIN_X}" y="{H - 18}" font-size="11" fill="#9A9488">'
        '实线=跨组件调用 · 虚线=自身处理 · 琥珀色=失败与重试 · 竖条=该端在本次步骤中被占用</text>'
    )
    out.append("</svg>")
    return "\n".join(out)


if __name__ == "__main__":
    svg = build()
    io.open(OUT, "w", encoding="utf-8", newline="\n").write(svg)
    print(f"已生成 {OUT}（{len(svg)} 字节）")
