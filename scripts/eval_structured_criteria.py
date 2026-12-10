"""验证：官方推荐的「对象形式 criteria」是否比我的字符串写法更强。

官方文档 Choice 页「Structured instructions and criteria」明确写：
> 当两个选项相似、模型反复混淆时，用**对象**描述每个选项，给它
> **覆盖什么 / 什么属于相邻选项 / 几个例子** 的字段。

官方示例：
    "criteria": {
        "return_policy": {
            "what": "Whether and how an item can be returned",
            "not_for": "Progress of a return already sent",
            "examples": ["Can I return shoes I've worn once?"]
        }
    }

而我之前一直用字符串，这很可能就是「判不准」的真正原因。

本实验对比三种写法（同一批记忆、端点、阈值）：
    A 字符串简短
    B 字符串详细
    C 对象形式（官方推荐）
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

# 6 条记忆：2 条字面、2 条语义泛化、2 条负例
MEMORIES = [
    ("字面·星巴克", "星巴克课程数据修复",
     {"title": "星巴克课程数据可见性修复",
      "summary": "修复星巴克课程学习数据重复计数与派生字段空值问题"}),
    ("字面·安踏", "安踏AI陪练一期",
     {"title": "安踏AI陪练一期上线复盘",
      "summary": "12月上线后的复盘，话术训练效果与评分算法表现"}),
    ("泛化·重复统计", "星巴克课程数据修复",
     {"title": "学员学习记录被重复统计的问题定位",
      "summary": "同一名学员的学时被算了两次，部分字段读出来是空的"}),
    ("泛化·话术训练", "安踏AI陪练一期",
     {"title": "销售话术训练效果不理想的排查",
      "summary": "门店反馈练完没有反馈，检查了打分逻辑和题库配置"}),
    ("负例·待办回滚", NONE_KEY,
     {"title": "星巴克待办适配改动回滚",
      "summary": "保持待办原有历史行为，回滚新增适配"}),
    ("负例·PG调优", NONE_KEY,
     {"title": "PostgreSQL 连接池调优",
      "summary": "调整连接池大小与超时参数"}),
]

PROJECT_IDS = ["星巴克课程数据修复", "安踏AI陪练一期", "福耀库存同步联调"]

# A 字符串简短
VARIANTS_A = {
    "星巴克课程数据修复": "修复星巴克课程学习数据的重复计数和派生字段空值问题",
    "安踏AI陪练一期": "12月前完成AI陪练上线，覆盖销售话术训练",
    "福耀库存同步联调": "完成库存字段映射与增量同步，解决门店对账差异",
}

# B 字符串详细（我之前的做法）
VARIANTS_B = {
    "星巴克课程数据修复": ("修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度、"
                          "课程可见性、学员学时统计口径、学习明细表空值回填；"
                          "常见现象是学员学时被重复计算、课程数据在汇总表里看不到"),
    "安踏AI陪练一期": ("12月前完成 AI 陪练功能上线，覆盖销售话术训练、门店演练、售后模拟；"
                      "涉及评分算法、话术库、训练效果打分；"
                      "常见现象是练完没有反馈、打分不准确、题库配置不生效"),
    "福耀库存同步联调": ("完成库存字段映射与增量同步联调，解决门店库存对账差异；"
                        "涉及实时库存、中台库存、增量同步字段映射；"
                        "常见现象是门店库存数与后台不一致、同步延迟"),
}

# C 对象形式（官方推荐）：what / not_for / examples
VARIANTS_C = {
    "星巴克课程数据修复": {
        "what": "修复星巴克课程学习数据的重复计数、派生字段空值，以及课程数据可见性问题",
        "not_for": "星巴克租户的其他业务线工作（待办、会员积分、门店巡检、订单等），"
                   "也不包括其他客户的任何工作",
        "examples": [
            "学员学时被重复计算两次，排查并修正统计口径",
            "课程学习数据在汇总表里看不到，定位过滤条件",
            "课程明细表账号类型字段读出来是空的，生成回填脚本",
        ],
    },
    "安踏AI陪练一期": {
        "what": "安踏 AI 陪练产品的建设与上线，含销售话术训练、门店演练、评分算法、话术库",
        "not_for": "安踏的其他项目（如门店 POS、会员体系），也不包括其他客户的陪练需求",
        "examples": [
            "门店反馈练完没有反馈，检查打分逻辑和题库配置",
            "话术训练效果不理想，调整评分算法参数",
            "陪练题库配置不生效，排查加载流程",
        ],
    },
    "福耀库存同步联调": {
        "what": "福耀库存数据的字段映射与增量同步，含门店库存对账",
        "not_for": "福耀的其他系统工作，也不包括其他客户的库存需求",
        "examples": [
            "门店实时库存数与中台不一致，排查增量同步",
            "库存字段映射错误导致数量对不上",
            "库存同步延迟，检查调度链路",
        ],
    },
}

# 官方示例里 instructions 也用对象：{question, focus}
INSTRUCTIONS_OBJ = {
    "question": "这条工程记忆属于哪个项目？",
    "focus": "判断这条记忆记录的工作，出自哪个项目的交付范围。"
             "只依据记忆里描述的实际工作内容，不要因为出现了某个客户名就归给它。",
}


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask(base: str, token: str, model: str, state: dict,
        criteria: dict, use_obj_instructions: bool) -> tuple[str, float]:
    instructions = INSTRUCTIONS_OBJ if use_obj_instructions else INSTRUCTIONS_OBJ["question"]
    payload = {"model": model, "state": state,
               "questions": {"p": {"type": "choice",
                                   "instructions": instructions,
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
    conf = answer.get("x_jev_confidence", answer.get("answer_confidence",
                                                     probs.get(choice, 0)))
    p = 0.0 if choice == NONE_KEY else float(probs.get(choice, conf) or 0)
    return choice, p


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--model", default="laya-multilingual")
    args = parser.parse_args()
    token = read_token()
    print(f"端点 {args.base}  模型 {args.model}\n")

    runs = {
        "A 字符串简短": (VARIANTS_A, False),
        "B 字符串详细": (VARIANTS_B, False),
        "C 对象(官方)": (VARIANTS_C, True),
    }

    details: dict[str, list[tuple[str, float]]] = {}
    for label, (table, obj_instr) in runs.items():
        criteria = dict(table)
        criteria[NONE_KEY] = (
            {"what": "不属于以上任何项目的工作", 
             "not_for": "以上任何一个项目范围内的交付",
             "examples": ["数据库连接池参数调整", "公司内网 DNS 配置", "通用工具脚本"]}
            if obj_instr else "不属于以上任何项目")
        rows = []
        for _name, truth, state in MEMORIES:
            started = time.time()
            try:
                choice, p = ask(args.base, token, args.model, state, criteria, obj_instr)
                ok = choice == truth
                rows.append((f"{'✓' if ok else '✗'}{p:.2f}", p, ok))
            except Exception as exc:                          # noqa: BLE001
                rows.append((f"ERR", 0.0, False))
            _ = time.time() - started
        details[label] = [(r[0], r[1]) for r in rows]
        hits = sum(1 for r in rows if r[2])
        auto = sum(1 for r in rows if r[1] >= 0.9)
        print(f"{label:14s} 命中 {hits}/6  auto {auto}  " +
              " ".join(r[0] for r in rows))

    print("\n=== 逐条对照 ===")
    names = list(runs)
    print("用例".ljust(18) + "".join(n.split()[0].rjust(12) for n in names))
    print("-" * (18 + 12 * len(names)))
    for index, (label, _t, _s) in enumerate(MEMORIES):
        cells = [details[n][index][0] for n in names]
        print(label.ljust(18) + "".join(c.rjust(12) for c in cells))

    print("\n=== 结论 ===")
    for label in names:
        rows = details[label]
        hits = sum(1 for r in rows if r[1] > 0 and r[0].startswith("✓"))
        # 用 (✓/✗) 前缀统计
        hits = sum(1 for cell, _p in rows if cell.startswith("✓"))
        auto = sum(1 for _c, p in rows if p >= 0.9)
        avg = sum(p for _c, p in rows) / len(rows)
        print(f"  {label:14s} 命中 {hits}/6  auto {auto}/6  平均置信 {avg:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
