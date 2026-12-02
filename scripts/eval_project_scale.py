"""验证：项目名式描述 + 全量候选 是否稳定，以及项目数扩大后的表现。

前一轮发现（6 条星巴克记忆、4 张卡）：
    D0 只有项目名（"星巴克课程空值字段治理"）  → 6/6 = 100%
    D1 业务语言描述                          → 5/6
    D2 加技术记号                            → 4/6
    D3 类别定义式（what/not_for/特征）          → 5/6

**描述越短越准**，因为项目名里的区分词（"空值字段" vs "通关状态"）正是记忆里的关键词，
加长描述反而稀释了它。

本实验回答两个问题：
    1 这个 100% 稳不稳（重复 3 轮）
    2 项目数 4 → 10 → 20 时还准吗（真实场景项目会变多）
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

# 4 张真卡（描述 = 项目名，即 D0）
REAL = {
    "sbux-null-field": "星巴克课程空值字段治理",
    "sbux-pass-status": "星巴克课程通关状态修复",
    "fuyao-doc": "福耀改善提案数据文档交付",
    "sh-long-duration": "中国双汇学习时长数据修复",
}

# 干扰卡（模拟项目变多）
FILLER = {
    "anta-ai-coach": "安踏AI陪练一期上线",
    "fuyao-inventory": "福耀库存同步联调",
    "heytea-member": "喜茶会员积分改造",
    "lego-inspection": "乐高门店巡检优化",
    "bsd-channel": "波司登渠道数据看板",
    "haday-recipe": "海天调味配方管理",
    "swatch-service": "瑞表售后工单系统",
    "yadea-training": "雅迪经销商培训",
    "semir-masterdata": "森马商品主数据治理",
    "wanda-schedule": "万达影城排片优化",
    "xcy-fee": "新城悦物业费催缴",
    "jfc-chain": "快乐蜂连锁门店档案",
    "zlc-jewelry": "周六福珠宝库存",
    "ninebot-firmware": "九号平衡车固件升级",
    "dkt-course": "兜课堂课程管理",
    "cncnd-contract": "建发股份合同审批",
}

MEMORIES = [
    ("空值·全量修复", "sbux-null-field",
     {"title": "starbucks_full_null_field_remediation",
      "summary": "Diagnose and remediate 9.23 million empty account_type/user_status "
                 "fields in Starbucks course learn detail table"}),
    ("空值·派生字段", "sbux-null-field",
     {"title": "starbucks学习汇总表派生字段空值",
      "summary": "学员学习汇总表的派生字段存在大量空值，account_type 与 user_status 未正确写入"}),
    ("空值·脏数据清理", "sbux-null-field",
     {"title": "课程明细表空值脏数据治理",
      "summary": "course_learn_detail 表的 account_type 字段为空导致下游统计缺失"}),
    ("通关·状态不一致", "sbux-pass-status",
     {"title": "starbucks_course_pass_status_etl_bugfix",
      "summary": "Fix the bug where Starbucks V4 course pass_status is inconsistent with "
                 "V3 business table due to ETL window missing history data"}),
    ("通关·漏判修复", "sbux-pass-status",
     {"title": "课程通关状态漏判修复",
      "summary": "学员明明通过了课程但 pass_status 仍为未通过，ETL 窗口漏了历史数据"}),
    ("通关·V4与V3对不上", "sbux-pass-status",
     {"title": "V4课程表通关状态与业务表不一致",
      "summary": "V4 的 pass_status 与 V3 业务表对不上，ETL 增量窗口丢数据"}),
    ("福耀·ER图", "fuyao-doc",
     {"title": "福耀改善提案ER图交付",
      "summary": "为福耀客户产出业务数据 ER 图，覆盖改善提案主数据模型"}),
    ("福耀·数据字典", "fuyao-doc",
     {"title": "福耀改善提案数据字典",
      "summary": "整理改善提案相关表的字段说明，输出数据字典文档"}),
    ("双汇·时长膨胀", "sh-long-duration",
     {"title": "中国双汇学习时长膨胀修复",
      "summary": "学习时长统计出现膨胀，排查发现重复累加"}),
    ("双汇·零值回填", "sh-long-duration",
     {"title": "双汇学习时长零值回填",
      "summary": "部分学员学习时长为零，需要从明细表回填"}),
]


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask(base: str, token: str, model: str, state: dict, criteria: dict) -> tuple[str, float]:
    payload = {"model": model, "state": state,
               "questions": {"q": {"type": "choice",
                                   "instructions": "这条工程记忆属于哪个项目？",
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


def run(base: str, token: str, model: str, n_projects: int) -> tuple[int, int, list]:
    table = dict(REAL)
    for name, desc in list(FILLER.items())[:max(0, n_projects - len(REAL))]:
        table[name] = desc
    criteria = dict(table)
    criteria[NONE_KEY] = "不属于以上任何项目"
    hits = 0
    auto = 0
    detail = []
    for label, truth, state in MEMORIES:
        try:
            choice, conf = ask(base, token, model, state, criteria)
        except Exception as exc:                              # noqa: BLE001
            detail.append((label, "[ERR]", 0.0, False))
            continue
        ok = choice == truth
        hits += ok
        auto += conf >= 0.8
        detail.append((label, choice, conf, ok))
    return hits, auto, detail


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--model", default="laya-multilingual")
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    token = read_token()
    print(f"端点 {args.base}  模型 {args.model}\n")

    print(f"{'项目数':>8s} {'轮次':>6s} {'命中':>8s} {'auto(≥0.8)':>12s}")
    print("-" * 40)
    results: dict[int, list[tuple[int, int]]] = {}
    for n in (4, 10, 20):
        for rnd in range(1, args.rounds + 1):
            hits, auto, _detail = run(args.base, token, args.model, n)
            results.setdefault(n, []).append((hits, auto))
            print(f"{n:>8d} {rnd:>6d} {hits:>5d}/{len(MEMORIES):<3d} "
                  f"{auto:>12d}")

    print("\n=== 结论 ===")
    for n, rows in results.items():
        hits = [h for h, _ in rows]
        print(f"  {n:2d} 个项目：命中 {min(hits)}~{max(hits)}/{len(MEMORIES)}"
              f"  稳定={'是' if len(set(hits)) == 1 else '否'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
