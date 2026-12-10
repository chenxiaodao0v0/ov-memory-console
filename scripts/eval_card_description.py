"""关键验证：把项目卡片描述写成「清晰互斥的类别定义」，能否救回同客户细分。

前提（通用能力评测结论）：laya 在标准 NLP 决策任务上 88%（情感 100%、NLI 100%、主题 90%），
**超过官方自报基准**。所以它不是「能力弱」，是任务设计问题。

假设：通用任务里 criteria 是**清晰、互斥、带典型特征**的类别定义，例如
    "negative": "Expressing dissatisfaction, complaint, or a bad experience"
而我们的项目卡片描述是模糊的业务语言，例如
    "修复星巴克课程学习数据的重复计数和派生字段空值问题"

本实验对比三档描述（同一批星巴克记忆、同一端点、同一阈值）：
    D1 现状（业务语言，一句话）
    D2 加技术记号（写出 account_type / pass_status 这类字段名）
    D3 类别定义式（what / not_for / 典型特征，仿通用任务的写法）

如果 D2/D3 能显著提升，说明「项目卡片描述该怎么写」有明确答案。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.paths import ROOT                                       # noqa: E402

NONE_KEY = "以上都不是"

# 星巴克两个「同客户、同域」的项目 —— 这是 laya 唯一全错的一类
CARDS = ["sbux-null-field", "sbux-pass-status", "fuyao-doc", "sh-long-duration"]

# 6 条星巴克记忆：前 3 条属于「空值字段治理」，后 3 条属于「通关状态修复」
MEMORIES = [
    ("空值·全量修复", "sbux-null-field",
     {"title": "starbucks_full_null_field_remediation",
      "summary": "Diagnose and remediate 9.23 million empty account_type/user_status "
                 "fields in Starbucks course learn detail table, build idempotent backfill"}),
    ("空值·派生字段", "sbux-null-field",
     {"title": "starbucks学习汇总表派生字段空值",
      "summary": "学员学习汇总表的派生字段存在大量空值，account_type 与 user_status "
                 "两个字段未正确写入，需要全量回填"}),
    ("空值·脏数据清理", "sbux-null-field",
     {"title": "课程明细表空值脏数据治理",
      "summary": "course_learn_detail 表的 account_type 字段为空导致下游统计缺失，"
                 "做数据治理与回填校验"}),
    ("通关·状态不一致", "sbux-pass-status",
     {"title": "starbucks_course_pass_status_etl_bugfix",
      "summary": "Fix the bug where Starbucks V4 course pass_status is inconsistent with "
                 "V3 business table due to ETL window missing history data, 173 records"}),
    ("通关·漏判修复", "sbux-pass-status",
     {"title": "课程通关状态漏判修复",
      "summary": "学员明明通过了课程但 pass_status 仍为未通过，原因是 ETL 窗口漏了历史数据，"
                 "修复 173 条异常记录"}),
    ("通关·V4与V3对不上", "sbux-pass-status",
     {"title": "V4课程表通关状态与业务表不一致",
      "summary": "V4 的 pass_status 与 V3 业务表对不上，排查是 ETL 增量窗口丢数据"}),
]

# 三档描述
DESCRIPTIONS = {
    "D0 只有项目名": {
        "sbux-null-field": "星巴克课程空值字段治理",
        "sbux-pass-status": "星巴克课程通关状态修复",
        "fuyao-doc": "福耀改善提案数据文档交付",
        "sh-long-duration": "中国双汇学习时长数据修复",
    },
    "D1 现状（业务语言）": {
        "sbux-null-field": "修复星巴克课程学习数据的重复计数和派生字段空值问题",
        "sbux-pass-status": "修复星巴克课程通关状态与业务表不一致的问题",
        "fuyao-doc": "为福耀客户产出可交付的业务数据文档",
        "sh-long-duration": "修复中国双汇学习时长数据异常",
    },
    "D2 加技术记号": {
        "sbux-null-field": ("修复星巴克课程学习明细表的**空值字段**问题："
                           "account_type、user_status 字段为空，需全量回填（923 万行）"),
        "sbux-pass-status": ("修复星巴克课程**通关状态**问题：pass_status 字段与 V3 业务表不一致，"
                            "ETL 增量窗口漏历史数据（173 条）"),
        "fuyao-doc": "为福耀客户产出 ER 图、数据字典、PDF 交付包等业务数据文档",
        "sh-long-duration": "修复中国双汇学习时长数据膨胀、零值回填等异常",
    },
    "D3 类别定义式（what/not_for/特征）": {
        "sbux-null-field": (
            "what: 星巴克课程学习明细表的**字段值缺失**治理，核心字段是 account_type、user_status\n"
            "not_for: 通关状态判定错误、数据可见性过滤、ETL 窗口漏数\n"
            "典型特征: 「空值」「回填」「923 万行」「字段未写入」「脏数据」"),
        "sbux-pass-status": (
            "what: 星巴克课程**通关状态（pass_status）判定结果**与业务表不一致的修复\n"
            "not_for: 字段为空、数据回填、空值治理\n"
            "典型特征: 「通关状态」「pass_status」「V4 与 V3 不一致」「ETL 窗口漏数」「173 条」"),
        "fuyao-doc": (
            "what: 为福耀客户产出可交付的业务数据文档（ER 图、数据字典、PDF）\n"
            "not_for: 数据修复、字段治理\n"
            "典型特征: 「交付」「文档」「ER 图」「数据字典」"),
        "sh-long-duration": (
            "what: 中国双汇学习时长数据的异常修复\n"
            "not_for: 星巴克、福耀的任何工作\n"
            "典型特征: 「学习时长」「时长膨胀」「零值」「异常值」"),
    },
}

QUESTION = "这条工程记忆属于哪个项目？"


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask(base: str, token: str, model: str, state: dict, criteria: dict) -> tuple[str, float]:
    payload = {"model": model, "state": state,
               "questions": {"q": {"type": "choice", "instructions": QUESTION,
                                   "criteria": criteria}}}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{base.rstrip('/')}/v1/systemone",
                                     data=body, method="POST", headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        answer = json.loads(response.read().decode("utf-8"))["answers"]["q"]
    probs = answer.get("probabilities") or {}
    choice = str(answer.get("choice") or "")
    conf = answer.get("confidence")
    return choice, float(conf) if isinstance(conf, (int, float)) else float(
        probs.get(choice, 0) or 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--model", default="laya-multilingual")
    args = parser.parse_args()
    token = read_token()
    print(f"端点 {args.base}\n")
    print("星巴克两个「同客户、同域」项目 —— laya 唯一全错的一类\n")

    summary: dict[str, list[bool]] = {}
    matrix: dict[str, list[tuple[str, float]]] = {}
    for tier, table in DESCRIPTIONS.items():
        criteria = dict(table)
        criteria[NONE_KEY] = "不属于以上任何项目"
        cells = []
        for label, truth, state in MEMORIES:
            try:
                choice, conf = ask(args.base, token, args.model, state, criteria)
            except Exception as exc:                          # noqa: BLE001
                cells.append(("[ERR]", 0.0))
                summary.setdefault(tier, []).append(False)
                continue
            ok = choice == truth
            cells.append((choice, conf))
            summary.setdefault(tier, []).append(ok)
        matrix[tier] = cells

    names = list(DESCRIPTIONS)
    print("记忆".ljust(20) + "".join(n.split()[0].rjust(16) for n in names))
    print("-" * (20 + 16 * len(names)))
    for index, (label, truth, _state) in enumerate(MEMORIES):
        row = []
        for tier in names:
            choice, conf = matrix[tier][index]
            ok = choice == truth
            short = {"sbux-null-field": "空值", "sbux-pass-status": "通关",
                     "fuyao-doc": "福耀", "sh-long-duration": "双汇"}.get(choice, choice[:6])
            row.append(f"{'✓' if ok else '✗'}{short} {conf:.2f}")
        print(f"{label:20s}" + "".join(c.rjust(16) for c in row))

    print("-" * (20 + 16 * len(names)))
    print("命中".ljust(20) + "".join(
        f"{sum(summary[t])}/{len(summary[t])}".rjust(16) for t in names))

    print("\n=== 汇总 ===")
    for tier in names:
        hits = sum(summary[tier])
        total = len(summary[tier])
        print(f"  {tier:26s} {hits}/{total} = {hits / max(total, 1):.0%}")

    print("\n=== 只看「星巴克两条互斥」的区分（前 3 条 vs 后 3 条）===")
    for tier in names:
        cells = matrix[tier]
        null_ok = sum(1 for i in range(3) if cells[i][0] == "sbux-null-field")
        pass_ok = sum(1 for i in range(3, 6) if cells[i][0] == "sbux-pass-status")
        print(f"  {tier:26s} 空值 {null_ok}/3   通关 {pass_ok}/3")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
