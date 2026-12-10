"""三个置信度字段，哪个才适合做「该不该自动归集」的阈值。

官方文档对 Choice 的定义：
    choice        : probabilities 里最大的那个选项
    probabilities : 完整分布，和为 1
    confidence    : 由 probabilities 的**分布集中程度**算出。平坦=低，单峰=高

而 laya 实现里还有两个额外字段：
    answer_confidence = probabilities[choice]（选中项概率）
    x_jev_confidence  = 另一个值，疑似校准后的置信度

对「自动归集」这个决策，我们要的到底是哪个？
    用 probabilities[choice]：问「这条有多可能属于它」
    用 confidence：问「模型对自己的判断有多确定」

两者不等价。选项少时 probabilities[choice] 容易虚高；
而 confidence 会在分布平坦时压低，正好对应「模型也拿不准」。

本实验对比三者在「判对/判错」上的区分度。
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

PROJECTS = {
    "星巴克课程数据修复": "修复星巴克课程学习数据的重复计数和派生字段空值问题",
    "安踏AI陪练一期": "12月前完成AI陪练上线，覆盖销售话术训练",
    "福耀库存同步联调": "完成库存字段映射与增量同步，解决门店对账差异",
}

CASES = [
    ("字面·星巴克", "星巴克课程数据修复", True,
     {"title": "星巴克课程数据可见性修复", "summary": "修复星巴克课程学习数据重复计数与派生字段空值问题"}),
    ("字面·安踏", "安踏AI陪练一期", True,
     {"title": "安踏AI陪练一期上线复盘", "summary": "12月上线后的复盘，话术训练效果与评分算法表现"}),
    ("字面·福耀", "福耀库存同步联调", True,
     {"title": "福耀库存字段映射联调", "summary": "完成库存字段映射与增量同步，解决门店对账差异"}),
    ("泛化·重复统计", "星巴克课程数据修复", True,
     {"title": "学员学习记录被重复统计的问题定位", "summary": "同一名学员的学时被算了两次，部分字段读出来是空的"}),
    ("泛化·话术训练", "安踏AI陪练一期", True,
     {"title": "销售话术训练效果不理想的排查", "summary": "门店反馈练完没有反馈，检查了打分逻辑和题库配置"}),
    ("泛化·库存对不上", "福耀库存同步联调", True,
     {"title": "门店库存数和后台对不上", "summary": "实时库存与中台不一致，排查增量同步字段映射"}),
    ("负例·待办回滚", NONE_KEY, False,
     {"title": "星巴克待办适配改动回滚", "summary": "保持待办原有历史行为，回滚新增适配"}),
    ("负例·PG调优", NONE_KEY, False,
     {"title": "PostgreSQL 连接池调优", "summary": "调整连接池大小与超时参数"}),
    ("负例·DNS", NONE_KEY, False,
     {"title": "公司内网 DNS 解析异常处理", "summary": "修复内网域名解析超时，调整上游配置"}),
    ("跨语言·英记忆中选项", "星巴克课程数据修复", True,
     {"title": "Starbucks course data visibility fix",
      "summary": "Diagnose why two users' course learning data is not visible in Starbucks course summary tables"}),
]


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask(base: str, token: str, model: str, state: dict) -> dict:
    criteria = dict(PROJECTS)
    criteria[NONE_KEY] = "不属于以上任何项目"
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
        return json.loads(response.read().decode("utf-8"))["answers"]["p"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--model", default="laya-multilingual")
    args = parser.parse_args()
    token = read_token()
    print(f"端点 {args.base}  模型 {args.model}\n")

    rows = []
    print(f"{'用例':20s} {'判对':4s} {'p[choice]':>10s} {'conf':>8s} {'x_jev':>8s}")
    print("-" * 56)
    for label, truth, should, state in CASES:
        try:
            answer = ask(args.base, token, args.model, state)
        except Exception as exc:                              # noqa: BLE001
            print(f"{label:20s} ERR {type(exc).__name__}")
            continue
        probs = answer.get("probabilities") or {}
        choice = str(answer.get("choice") or "")
        p_choice = float(probs.get(choice, 0) or 0)
        conf = answer.get("confidence")
        x_jev = answer.get("x_jev_confidence")
        ok = (choice == truth)
        rows.append({"label": label, "should": should, "ok": ok, "choice": choice,
                     "p_choice": p_choice,
                     "conf": float(conf) if isinstance(conf, (int, float)) else None,
                     "x_jev": float(x_jev) if isinstance(x_jev, (int, float)) else None})
        print(f"{label:20s} {'✓' if ok else '✗':4s} {p_choice:10.3f} "
              f"{(f'{conf:.3f}' if isinstance(conf, (int, float)) else '—'):>8s} "
              f"{(f'{x_jev:.3f}' if isinstance(x_jev, (int, float)) else '—'):>8s}")

    print("\n=== 区分度：判对组 vs 判错组的均值差（越大越有判别力）===")
    for field in ("p_choice", "conf", "x_jev"):
        good = [r[field] for r in rows if r["ok"] and r[field] is not None]
        bad = [r[field] for r in rows if not r["ok"] and r[field] is not None]
        if not good or not bad:
            continue
        mg = sum(good) / len(good)
        mb = sum(bad) / len(bad)
        print(f"  {field:10s} 判对 {mg:.3f}({len(good)}条)  "
              f"判错 {mb:.3f}({len(bad)}条)  差距 {mg - mb:+.3f}")

    print("\n=== 误归风险：不该归的用例在各字段下的最大值（越低越安全）===")
    for field in ("p_choice", "conf", "x_jev"):
        vals = [r[field] for r in rows
                if not r["should"] and r[field] is not None]
        if vals:
            print(f"  {field:10s} 最大 {max(vals):.3f}  均值 {sum(vals) / len(vals):.3f}")

    print("\n=== 该归的用例：各字段最小值（看会不会被阈值误杀）===")
    for field in ("p_choice", "conf", "x_jev"):
        vals = [r[field] for r in rows if r["should"] and r[field] is not None]
        if vals:
            print(f"  {field:10s} 最小 {min(vals):.3f}  均值 {sum(vals) / len(vals):.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
