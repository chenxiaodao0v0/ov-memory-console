"""描述质量对判定的影响：项目描述写多细，直接决定模型能不能判准。

这是最可操作的一组实验——如果「把项目描述写详细」能显著提升准确率，
那问题就不在模型，而在我们怎么配置规则。
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

NONE_KEY = "以上都不是"

# 同一批记忆：真值 + 内容（不含项目关键词，考验语义泛化）
MEMORIES = [
    ("重复统计", "星巴克课程数据修复",
     {"title": "学员学习记录被重复统计的问题定位",
      "summary": "线上反馈同一名学员的学时被算了两次，另外部分字段读出来是空的，排查并修正了统计口径"}),
    ("话术训练无效", "安踏AI陪练一期",
     {"title": "销售话术训练效果不理想的排查",
      "summary": "门店反馈练完没有反馈，检查了打分逻辑和题库配置，调整后效果正常"}),
    ("库存对不上", "福耀库存同步联调",
     {"title": "门店库存数和后台对不上",
      "summary": "几家门店的实时库存与中台不一致，排查增量同步的字段映射，修正后一致"}),
    ("负例·待办回滚", NONE_KEY,
     {"title": "星巴克待办适配改动回滚",
      "summary": "保持待办原有历史行为，回滚新增的未完成类型适配"}),
]

# 三档描述质量
DESCRIPTIONS = {
    "A 极简（只有名称）": {
        "星巴克课程数据修复": None,
        "安踏AI陪练一期": None,
        "福耀库存同步联调": None,
    },
    "B 一句话目标": {
        "星巴克课程数据修复": "修复课程学习数据的重复计数和空值问题",
        "安踏AI陪练一期": "完成陪练功能上线，覆盖销售话术训练",
        "福耀库存同步联调": "完成库存字段映射与增量同步，解决门店对账差异",
    },
    "C 详细+团队黑话": {
        "星巴克课程数据修复": (
            "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度、课程可见性、"
            "学员学时统计口径、学习明细表空值回填；常见现象是学员学时被重复计算、"
            "课程数据在汇总表里看不到、部分字段读出来是空的"),
        "安踏AI陪练一期": (
            "12月前完成 AI 陪练功能上线，覆盖销售话术训练、门店演练、售后模拟；"
            "涉及评分算法、话术库、训练效果打分；常见现象是练完没有反馈、"
            "打分不准确、题库配置不生效"),
        "福耀库存同步联调": (
            "完成库存字段映射与增量同步联调，解决门店库存对账差异；"
            "涉及实时库存、中台库存、增量同步字段映射；"
            "常见现象是门店库存数与后台不一致、库存对不上、同步延迟"),
    },
}


def call(url: str, token: str, model: str, state: dict, criteria: dict) -> dict:
    payload = {"model": model, "state": state,
               "questions": {"p": {"type": "choice",
                                   "instructions": "这条工程记忆属于哪个项目？",
                                   "criteria": criteria}}}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{url.rstrip('/')}/v1/systemone",
                                     data=body, method="POST", headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    url = os.environ.get("EVAL_URL", "http://127.0.0.1:8788")
    model = os.environ.get("EVAL_MODEL", "laya-rl-agent")
    token = os.environ.get("JEV_REMOTE_TOKEN", "")
    print(f"端点 {url}  模型 {model}\n")

    results = {}
    for tier, table in DESCRIPTIONS.items():
        criteria = {}
        for key, desc in table.items():
            criteria[key] = desc if desc else key
        criteria[NONE_KEY] = "不属于以上任何项目"
        hits = 0
        cells = []
        for label, truth, state in MEMORIES:
            started = time.time()
            try:
                data = call(url, token, model, state, criteria)
                answer = data["answers"]["p"]
                choice = answer.get("choice")
                probs = answer.get("probabilities") or {}
                p = 0.0 if choice == NONE_KEY else float(probs.get(truth, 0.0))
                ok = choice == truth
                # 判 none 但真值不是 none，也算失败
                hits += ok
                cells.append(f"{'✓' if ok else '✗'}{label}({p:.2f})")
            except Exception as exc:                          # noqa: BLE001
                cells.append(f"[ERR]{label}")
            _ = time.time() - started
        results[tier] = (hits, cells)
        print(f"{tier:20s} {hits}/4  " + "  ".join(cells))

    print("\n=== 结论 ===")
    for tier, (hits, _) in results.items():
        print(f"  {tier:20s} {hits}/4 = {hits / 4:.0%}")
    best = max(results.items(), key=lambda kv: kv[1][0])
    print(f"  最佳：{best[0]}（{best[1][0]}/4）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
