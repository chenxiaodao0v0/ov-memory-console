"""Jev 模型能力评测：多维度、有真值、可复现。

目的：回答「这个模型能力够不够」这类问题，而不是凭几个例子下判断。
所有用例都有明确真值，跑完直接出准确率。

维度：
    1 中文·字面重合      项目名/关键词直接出现在记忆里
    2 中文·语义泛化      换个说法（同义词、业务黑话），不出现原词
    3 中文·负例          同客户但不同项目 / 完全无关
    4 英文·同语言        英文记忆 + 英文选项
    5 英文·跨语言        英文记忆 + 中文选项
    6 中文记忆+英文选项  反向跨语言
    7 Noul 是非判断
    8 Score 分级打分
    9 选项数量影响      1 / 3 / 10 个选项

用法：
    python scripts/eval_jev.py --url http://127.0.0.1:8788 --model laya-rl-agent
    python scripts/eval_jev.py --url http://sm-ai.exeaiagent.com:5600 \
        --model laya-multilingual --token <key> --only 3,4,5
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

NONE_ZH = "以上都不是"
NONE_EN = "None of the above"

PROJECTS = {
    "zh": {
        "星巴克课程数据修复": "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度与可见性",
        "安踏AI陪练一期": "12月前完成陪练功能上线，覆盖销售话术训练，涉及评分算法与话术库",
        "福耀库存同步联调": "库存字段映射与增量同步，解决门店库存对账差异",
    },
    "en": {
        "Starbucks Course Data Fix": "Fix duplicate counting and empty derived fields of Starbucks course learning data, covering course progress and visibility",
        "ANTA AI Coaching Phase 1": "Launch AI coaching feature before December, covering sales script training, scoring algorithm and script library",
        "Fuyao Inventory Sync": "Map inventory fields and incremental sync, resolve store inventory reconciliation gaps",
    },
}

# (维度, 用例名, 真值项目, state, 语言)
CASES = [
    # ---- 维度1 中文·字面重合 ----
    ("1 中文·字面重合", 1, "星巴克课程数据修复", True, "zh",
     {"title": "星巴克课程数据可见性修复",
      "summary": "修复星巴克课程学习数据重复计数与派生字段空值问题"}),
    ("1 中文·字面重合", 2, "安踏AI陪练一期", True, "zh",
     {"title": "安踏AI陪练一期上线复盘", "summary": "12月上线后的复盘，话术训练效果与评分算法表现"}),
    ("1 中文·字面重合", 3, "福耀库存同步联调", True, "zh",
     {"title": "福耀库存字段映射联调", "summary": "完成库存字段映射与增量同步，解决门店对账差异"}),

    # ---- 维度2 中文·语义泛化（不出现原词）----
    ("2 中文·语义泛化", 1, "星巴克课程数据修复", True, "zh",
     {"title": "学员学习记录被重复统计的问题定位",
      "summary": "线上反馈同一名学员的学时被算了两次，另外部分字段读出来是空的，排查并修正了统计口径"}),
    ("2 中文·语义泛化", 2, "安踏AI陪练一期", True, "zh",
     {"title": "销售话术训练效果不理想的排查",
      "summary": "门店反馈练完没有反馈，检查了打分逻辑和题库配置，调整后效果正常"}),
    ("2 中文·语义泛化", 3, "福耀库存同步联调", True, "zh",
     {"title": "门店库存数和后台对不上",
      "summary": "几家门店的实时库存与中台不一致，排查增量同步的字段映射，修正后一致"}),

    # ---- 维度3 中文·负例 ----
    ("3 中文·负例", 1, NONE_ZH, False, "zh",
     {"title": "星巴克待办适配改动回滚",
      "summary": "保持待办原有历史行为，回滚新增的未完成类型适配"}),
    ("3 中文·负例", 2, NONE_ZH, False, "zh",
     {"title": "PostgreSQL 连接池调优", "summary": "调整连接池大小与超时参数，解决高峰期等待"}),
    ("3 中文·负例", 3, NONE_ZH, False, "zh",
     {"title": "公司内网 DNS 解析异常处理", "summary": "修复内网域名解析超时，调整上游服务器配置"}),

    # ---- 维度4 英文·同语言 ----
    ("4 英文·同语言", 1, "Starbucks Course Data Fix", True, "en",
     {"title": "Starbucks course data visibility fix",
      "summary": "Diagnose why two users' course learning data is not visible in Starbucks course summary tables, fix empty account_type filter"}),
    ("4 英文·同语言", 2, "ANTA AI Coaching Phase 1", True, "en",
     {"title": "ANTA AI coaching phase 1 launch retro",
      "summary": "Retro after December launch, sales script training effectiveness and scoring algorithm performance"}),
    ("4 英文·同语言", 3, "Fuyao Inventory Sync", True, "en",
     {"title": "Fuyao inventory field mapping integration",
      "summary": "Completed inventory field mapping and incremental sync, resolved store reconciliation gaps"}),

    # ---- 维度5 英文记忆 + 中文选项 ----
    ("5 英文记忆+中文选项", 1, "星巴克课程数据修复", True, "zh",
     {"title": "Starbucks course data visibility fix",
      "summary": "Diagnose why two users' course learning data is not visible in Starbucks course summary tables"}),
    ("5 英文记忆+中文选项", 2, "安踏AI陪练一期", True, "zh",
     {"title": "ANTA AI coaching phase 1 launch retro",
      "summary": "Retro after December launch, sales script training effectiveness"}),

    # ---- 维度6 中文记忆 + 英文选项 ----
    ("6 中文记忆+英文选项", 1, "Starbucks Course Data Fix", True, "en",
     {"title": "星巴克课程数据可见性修复",
      "summary": "修复星巴克课程学习数据重复计数与派生字段空值问题"}),
    ("6 中文记忆+英文选项", 2, "ANTA AI Coaching Phase 1", True, "en",
     {"title": "安踏AI陪练一期上线复盘", "summary": "12月上线后的复盘，话术训练效果与评分算法表现"}),
]

NOUL_CASES = [
    ("Noul·明显是", "我买的东西三天没发货，请立刻退款", "用户是否要求退款？", True),
    ("Noul·明显否", "我想了解一下你们的企业版有多少个账号额度", "用户是否要求退款？", False),
    ("Noul·中文含安踏", "这次是安踏那边提出的新需求，要改陪练题库", "这条内容是否涉及客户安踏？", True),
    ("Noul·不应涉及", "调整数据库连接池大小解决超时", "这条内容是否涉及客户安踏？", False),
]

SCORE_CASES = [
    ("Score·紧急", "系统全线宕机，客户无法下单，现在就要恢复", 
     ["可以稍后处理", "本周内处理", "立即处理，已阻塞业务"], 2),
    ("Score·不紧急", "有空的时候帮忙看看这个文档排版", 
     ["可以稍后处理", "本周内处理", "立即处理，已阻塞业务"], 0),
]


def call(url: str, token: str, payload: dict, timeout: float = 60) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{url.rstrip('/')}/v1/systemone",
                                     data=body, method="POST", headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def build_choice(lang: str, keys: list[str] | None = None):
    table = PROJECTS[lang]
    if keys is not None:
        table = {k: v for k, v in table.items() if k in keys}
    criteria = dict(table)
    criteria[NONE_ZH if lang == "zh" else NONE_EN] = (
        "不属于以上任何项目" if lang == "zh" else "Not any of the above")
    question = ("这条工程记忆属于哪个项目？" if lang == "zh"
                else "Which project does this engineering memory belong to?")
    return criteria, question, (NONE_ZH if lang == "zh" else NONE_EN)


def run_choice(url: str, token: str, model: str, dim: str, name: int, truth: str,
               expect_belong: bool, lang: str, state: dict, only: set[str]) -> dict | None:
    if only and dim.split()[0] not in only:
        return None
    criteria, question, none_key = build_choice(lang)
    started = time.time()
    try:
        data = call(url, token, {"model": model, "state": state,
                                 "questions": {"p": {"type": "choice",
                                                     "instructions": question,
                                                     "criteria": criteria}}})
    except Exception as exc:                                  # noqa: BLE001
        return {"dim": dim, "name": name, "error": f"{type(exc).__name__}: {exc}"}
    answer = data["answers"]["p"]
    probs = answer.get("probabilities") or {}
    choice = answer.get("choice")
    belong = 0.0 if choice == none_key else float(probs.get(truth, 0.0))
    correct = (choice == truth) if expect_belong else (choice == none_key)
    return {"dim": dim, "name": name, "truth": truth, "choice": choice,
            "correct": correct, "p_truth": round(belong, 3),
            "sec": round(time.time() - started, 2)}


def run_noul(url: str, token: str, model: str, only: set[str]) -> list[dict]:
    if only and "7" not in only:
        return []
    out = []
    for label, text, question, expect in NOUL_CASES:
        try:
            data = call(url, token, {"model": model, "state": {"body": text},
                                     "questions": {"q": {"type": "noul",
                                                         "instructions": question}}})
            value = float(data["answers"]["q"]["noul"])
            out.append({"label": label, "value": round(value, 3),
                        "correct": (value >= 0.5) == expect})
        except Exception as exc:                              # noqa: BLE001
            out.append({"label": label, "error": str(exc)[:80], "correct": False})
    return out


def run_score(url: str, token: str, model: str, only: set[str]) -> list[dict]:
    if only and "8" not in only:
        return []
    out = []
    for label, text, levels, expect in SCORE_CASES:
        try:
            data = call(url, token, {"model": model, "state": {"body": text},
                                     "questions": {"s": {"type": "score",
                                                         "instructions": "这件事有多紧急？",
                                                         "criteria": levels}}})
            answer = data["answers"]["s"]
            got = float(answer.get("score", -1))
            out.append({"label": label, "score": round(got, 2),
                        "expect_level": expect,
                        "correct": abs(got - expect) < 0.6})
        except Exception as exc:                              # noqa: BLE001
            out.append({"label": label, "error": str(exc)[:80], "correct": False})
    return out


def run_option_count(url: str, token: str, model: str, only: set[str]) -> list[dict]:
    """选项数量影响：同一记忆，1 个 / 3 个选项。"""
    if only and "9" not in only:
        return []
    state = {"title": "星巴克课程数据可见性修复",
             "summary": "修复星巴克课程学习数据重复计数与派生字段空值问题"}
    out = []
    for label, keys in (("只给目标项目", ["星巴克课程数据修复"]),
                        ("给全部 3 个项目", None)):
        criteria, question, none_key = build_choice("zh", keys)
        try:
            data = call(url, token, {"model": model, "state": state,
                                     "questions": {"p": {"type": "choice",
                                                         "instructions": question,
                                                         "criteria": criteria}}})
            answer = data["answers"]["p"]
            probs = answer.get("probabilities") or {}
            p = 0.0 if answer.get("choice") == none_key else float(
                probs.get("星巴克课程数据修复", 0.0))
            out.append({"label": label, "options": len(criteria),
                        "choice": answer.get("choice"), "p_target": round(p, 3),
                        "correct": p >= 0.7})
        except Exception as exc:                              # noqa: BLE001
            out.append({"label": label, "error": str(exc)[:80], "correct": False})
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8788")
    parser.add_argument("--model", default="laya-rl-agent")
    parser.add_argument("--token", default=os.environ.get("JEV_REMOTE_TOKEN", ""))
    parser.add_argument("--only", default="", help="只跑某几个维度，如 3,4,5")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    only = {x.strip() for x in args.only.split(",") if x.strip()}

    print(f"端点 {args.url}")
    print(f"模型 {args.model}")
    print(f"认证 {'有 token' if args.token else '无'}\n")

    rows = []
    for dim, name, truth, expect_belong, lang, state in CASES:
        row = run_choice(args.url, args.token, args.model, dim, name, truth,
                         expect_belong, lang, state, only)
        if row is None:
            continue
        rows.append(row)
        if row.get("error"):
            print(f"  [ERR] {dim}#{name}  {row['error'][:70]}")
        else:
            mark = "✓" if row["correct"] else "✗"
            print(f"  {mark} {dim:20s}#{name}  期望={row['truth'][:14]:16s} "
                  f"实得={str(row['choice'])[:14]:16s} p={row['p_truth']:.2f}")

    print("\n=== 各维度准确率 ===")
    dims: dict[str, list[bool]] = {}
    for row in rows:
        if "correct" in row:
            dims.setdefault(row["dim"], []).append(bool(row["correct"]))
    for dim in sorted(dims):
        hits = sum(dims[dim])
        total = len(dims[dim])
        print(f"  {dim:22s} {hits}/{total} = {hits / total:.0%}")
    all_ok = [v for vs in dims.values() for v in vs]
    if all_ok:
        print(f"  {'合计':22s} {sum(all_ok)}/{len(all_ok)} = "
              f"{sum(all_ok) / len(all_ok):.0%}")

    noul = run_noul(args.url, args.token, args.model, only)
    if noul:
        print("\n=== Noul 是非判断 ===")
        for row in noul:
            if row.get("error"):
                print(f"  [ERR] {row['label']}  {row['error']}")
            else:
                print(f"  {'✓' if row['correct'] else '✗'} {row['label']:16s} "
                      f"noul={row['value']:.3f}")

    scores = run_score(args.url, args.token, args.model, only)
    if scores:
        print("\n=== Score 分级打分 ===")
        for row in scores:
            if row.get("error"):
                print(f"  [ERR] {row['label']}  {row['error']}")
            else:
                print(f"  {'✓' if row['correct'] else '✗'} {row['label']:10s} "
                      f"score={row['score']:.2f} 期望档位={row['expect_level']}")

    options = run_option_count(args.url, args.token, args.model, only)
    if options:
        print("\n=== 选项数量影响 ===")
        for row in options:
            if row.get("error"):
                print(f"  [ERR] {row['label']}  {row['error']}")
            else:
                print(f"  {'✓' if row['correct'] else '✗'} {row['label']:16s} "
                      f"选项{row['options']}个  choice={row['choice']:20s} "
                      f"p_target={row['p_target']:.2f}")

    secs = [r["sec"] for r in rows if isinstance(r.get("sec"), (int, float))]
    if secs:
        secs.sort()
        print(f"\n延迟：中位 {secs[len(secs) // 2]:.2f}s  "
              f"p95 {secs[max(0, int(len(secs) * 0.95) - 1)]:.2f}s  （{len(secs)} 次）")

    if args.out:
        from pathlib import Path
        Path(args.out).write_text(json.dumps(
            {"url": args.url, "model": args.model, "rows": rows,
             "noul": noul, "score": scores, "options": options},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"明细已写入 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
