"""描述长度梯度：项目描述写多长，模型判得最准。

起因：同一条「重复统计」记忆
    criteria = "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度与可见性"  → p=0.87 (review)
    criteria = "修复星巴克课程学习数据的重复计数和派生字段空值问题"                      → p=0.97 (auto)

少了一句尾巴，从「需复核」变「自动归集」。这不是噪声，方向很明确：
**这个 322M encoder 的注意力容量有限，描述越长信噪比越低。**

本实验对每条记忆测 4 档描述长度，找出甜点。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.paths import ROOT                                       # noqa: E402

NONE_KEY = "以上都不是"

# 每条记忆：(名称, 真值项目, state)
MEMORIES = [
    ("泛化·重复统计", "星巴克课程数据修复",
     {"title": "学员学习记录被重复统计的问题定位",
      "summary": "同一名学员的学时被算了两次，部分字段读出来是空的"}),
    ("泛化·话术训练", "安踏AI陪练一期",
     {"title": "销售话术训练效果不理想的排查",
      "summary": "门店反馈练完没有反馈，检查了打分逻辑和题库配置"}),
    ("泛化·库存对不上", "福耀库存同步联调",
     {"title": "门店库存数和后台对不上",
      "summary": "实时库存与中台不一致，排查增量同步字段映射"}),
    ("字面·星巴克", "星巴克课程数据修复",
     {"title": "星巴克课程数据可见性修复",
      "summary": "修复星巴克课程学习数据重复计数与派生字段空值问题"}),
    ("负例·待办回滚", NONE_KEY,
     {"title": "星巴克待办适配改动回滚",
      "summary": "保持待办原有历史行为，回滚新增适配"}),
    ("负例·PG调优", NONE_KEY,
     {"title": "PostgreSQL 连接池调优", "summary": "调整连接池大小与超时参数"}),
]

# 四档描述：从关键词到一句话再到带补充说明
TIERS = {
    "T1 关键词短语": {
        "星巴克课程数据修复": "课程学习数据重复计数、空值字段",
        "安踏AI陪练一期": "AI陪练、销售话术训练",
        "福耀库存同步联调": "库存字段映射、增量同步",
    },
    "T2 一句话（无补充）": {
        "星巴克课程数据修复": "修复星巴克课程学习数据的重复计数和派生字段空值问题",
        "安踏AI陪练一期": "12月前完成AI陪练上线，覆盖销售话术训练",
        "福耀库存同步联调": "完成库存字段映射与增量同步，解决门店对账差异",
    },
    "T3 一句话+范围": {
        "星巴克课程数据修复": "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度与可见性",
        "安踏AI陪练一期": "12月前完成AI陪练上线，覆盖销售话术训练，涉及评分算法与话术库",
        "福耀库存同步联调": "完成库存字段映射与增量同步，解决门店对账差异，涉及实时库存与中台",
    },
    "T4 一句话+现象清单": {
        "星巴克课程数据修复": ("修复星巴克课程学习数据的重复计数和派生字段空值问题；"
                              "常见现象：学时被重复计算、字段读出来是空的"),
        "安踏AI陪练一期": ("12月前完成AI陪练上线，覆盖销售话术训练；"
                          "常见现象：练完没有反馈、打分不准、题库不生效"),
        "福耀库存同步联调": ("完成库存字段映射与增量同步，解决门店对账差异；"
                            "常见现象：库存数与后台不一致、同步延迟"),
    },
}


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask(base: str, token: str, model: str, state: dict, criteria: dict) -> tuple[str, float]:
    payload = {"model": model, "state": state,
               "questions": {"p": {"type": "choice",
                                   "instructions": "这条工程记忆属于哪个项目？",
                                   "criteria": criteria}}}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{base.rstrip('/')}/v1/systemone",
                                     data=body, method="POST", headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.loads(response.read().decode("utf-8"))
    answer = data["answers"]["p"]
    probs = answer.get("probabilities") or {}
    choice = str(answer.get("choice") or "")
    p = 0.0 if choice == NONE_KEY else float(probs.get(choice, answer.get("answer_confidence", 0)))
    return choice, p


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--model", default="laya-multilingual")
    args = parser.parse_args()
    token = read_token()
    print(f"端点 {args.base}  模型 {args.model}\n")

    summary: dict[str, list[bool]] = {}
    details: dict[str, list[tuple[str, str, float]]] = {}
    for tier, table in TIERS.items():
        criteria = dict(table)
        criteria[NONE_KEY] = "不属于以上任何项目"
        rows = []
        for label, truth, state in MEMORIES:
            started = time.time()
            try:
                choice, p = ask(args.base, token, args.model, state, criteria)
            except Exception as exc:                          # noqa: BLE001
                rows.append((label, f"[ERR {type(exc).__name__}]", 0.0))
                continue
            _ = time.time() - started
            ok = choice == truth
            rows.append((label, choice, p))
            summary.setdefault(tier, []).append(ok)
        details[tier] = rows
        hits = sum(1 for r in rows if r[1] == next(
            (t for lbl, t, _ in MEMORIES if lbl == r[0]), NONE_KEY))
        _ = hits

    # 打印矩阵
    names = list(TIERS)
    print("用例".ljust(20) + "".join(n.split()[0].rjust(14) for n in names))
    print("-" * (20 + 14 * len(names)))
    for index, (label, truth, _state) in enumerate(MEMORIES):
        cells = []
        for tier in names:
            _lbl, choice, p = details[tier][index]
            ok = choice == truth
            cells.append(f"{'✓' if ok else '✗'}{p:.2f}" if not choice.startswith("[ERR")
                         else "ERR")
        print(label.ljust(20) + "".join(c.rjust(14) for c in cells))

    print("-" * (20 + 14 * len(names)))
    print("命中".ljust(20) + "".join(
        f"{sum(summary[t])}/{len(summary[t])}".rjust(14) for t in names))
    print("自动归集".ljust(20) + "".join(
        f"{sum(1 for r in details[t] if r[2] >= 0.9)}".rjust(14) for t in names))

    print("\n=== 结论 ===")
    for tier in names:
        hits = sum(summary[tier])
        total = len(summary[tier])
        auto = sum(1 for r in details[tier] if r[2] >= 0.9)
        avg = sum(r[2] for r in details[tier]) / total
        print(f"  {tier:18s} 命中 {hits}/{total}  auto {auto}/{total}  平均置信 {avg:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
