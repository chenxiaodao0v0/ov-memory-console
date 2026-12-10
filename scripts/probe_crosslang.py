"""修正版：严格测「英文记忆能否被正确归属」。

上一版脚本有两个 bug：
  1. none 的 expect 写成 "none"，实际选项名是 "None of the above" / "以上都不是"
  2. C 组用中文选项但 expect 仍是英文键名，正确的选择被判成错误

本版统一用 project_id 做比对，避免语言差异污染判定。
"""

import json
import os
import urllib.request

URL = os.environ.get("JEV_URL", "http://192.168.30.100:8000")
TOKEN = os.environ.get("JEV_REMOTE_TOKEN", "")

# 真值一律用 id 表示，显示语言只是外壳
PROJECTS = [
    ("sbux", "Starbucks Course Data Fix", "星巴克课程数据修复",
     "Fix duplicate counting and empty derived fields in Starbucks course learning data, "
     "covering course progress and visibility",
     "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度与可见性"),
    ("anta", "ANTA AI Coaching Phase 1", "安踏AI陪练一期",
     "Launch the AI coaching feature before December, covering sales script training, "
     "scoring algorithm and script library",
     "12月前完成陪练功能上线，覆盖销售话术训练，涉及评分算法与话术库"),
    ("fuyao", "Fuyao Inventory Sync", "福耀库存同步联调",
     "Inventory field mapping and incremental sync, resolving store-level reconciliation differences",
     "库存字段映射与增量同步，解决门店库存对账差异"),
]

# 记忆：英文原文 / 中文译文 / 期望归属项目 id
MEMORIES = [
    ("星巴克·可见性",
     {"title": "starbucks_course_data_visibility_fix",
      "summary": "Diagnose why two specified users' course learning data is not visible in "
                 "Starbucks tenant's two course summary tables, locate the empty account_type / "
                 "user_status filter exclusion root cause, provide verified end-to-end fix script"},
     {"title": "修复星巴克租户课程数据可见性故障",
      "summary": "星巴克租户两名用户课程数据在两张汇总表不可见，排查定位过滤逻辑根因，输出经校验的端到端修复脚本"},
     "sbux"),
    ("星巴克·空值治理",
     {"title": "starbucks_full_null_field_remediation",
      "summary": "Diagnose and remediate 9.23 million empty account_type and user_status fields in "
                 "Starbucks course learn detail table, build idempotent backfill flow"},
     {"title": "星巴克空值字段全量修复治理",
      "summary": "星巴克5460万行学习明细表存923万空行，修复调度器报错，生成幂等回填流"},
     "sbux"),
    ("安踏·陪练复盘",
     {"title": "ANTA AI coaching phase 1 launch retro",
      "summary": "Post-launch review covering sales script training effectiveness and scoring "
                 "algorithm performance, script library iteration plan"},
     {"title": "安踏AI陪练一期上线复盘",
      "summary": "上线后复盘，覆盖销售话术训练效果与评分算法表现，话术库迭代计划"},
     "anta"),
    ("福耀·字段映射",
     {"title": "Fuyao inventory field mapping integration",
      "summary": "Complete inventory field mapping and incremental sync for Fuyao, resolve store "
                 "reconciliation differences"},
     {"title": "福耀库存字段映射联调",
      "summary": "完成福耀库存同步字段映射与增量同步，解决门店对账差异"},
     "fuyao"),
    ("无关·PG调优",
     {"title": "PostgreSQL connection pool tuning",
      "summary": "Adjust connection pool size and timeout parameters to solve peak hour waiting"},
     {"title": "PostgreSQL 连接池调优",
      "summary": "调整连接池大小与超时参数，解决高峰期连接等待"},
     "none"),
]


def post(payload: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(f"{URL}/v1/systemone", data=body, method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode())


def run_case(memory, mode: str) -> tuple[str, float]:
    """mode: en / zh。返回 (判出的项目 id, 该选项概率)。"""
    if mode == "en":
        criteria = {name_en: desc_en for _pid, name_en, _name_zh, desc_en, _desc_zh in PROJECTS}
        criteria["None of the above"] = "Not any of the above projects"
        to_id = {name_en: pid for pid, name_en, *_ in PROJECTS}
        to_id["None of the above"] = "none"
        instructions = "Which project does this engineering memory belong to?"
    else:
        criteria = {name_zh: desc_zh for _pid, _name_en, name_zh, _desc_en, desc_zh in PROJECTS}
        criteria["以上都不是"] = "不属于以上任何项目"
        to_id = {name_zh: pid for pid, _name_en, name_zh, *_ in PROJECTS}
        to_id["以上都不是"] = "none"
        instructions = "这条工程记忆属于哪个项目？"

    answers = post({"model": "multilingual", "state": memory,
                    "questions": {"project": {"type": "choice",
                                              "instructions": instructions,
                                              "criteria": criteria}}})
    answer = answers["answers"]["project"]
    choice = answer.get("choice")
    probability = (answer.get("probabilities") or {}).get(choice, 0.0)
    return to_id.get(choice, f"?{choice}"), probability


def main() -> int:
    for mode, label in (("zh", "中文记忆 + 中文选项"), ("en", "英文记忆 + 英文选项")):
        print(f"\n=== {label} ===")
        hits = 0
        for name, memory_en, memory_zh, expect in MEMORIES:
            memory = memory_en if mode == "en" else memory_zh
            got, probability = run_case(memory, mode)
            ok = got == expect
            hits += ok
            print(f"  {name:14s} {'✓' if ok else '✗'} 期望={expect:6s} 实际={got:6s} p={probability:.3f}")
        print(f"  命中 {hits}/{len(MEMORIES)}")

    # 交叉组合：记忆语言 × 选项语言
    print("\n=== 交叉组合（记忆语言 × 选项语言）===")
    for memory_mode in ("en", "zh"):
        for option_mode in ("en", "zh"):
            hits = 0
            details = []
            for name, memory_en, memory_zh, expect in MEMORIES:
                memory = memory_en if memory_mode == "en" else memory_zh
                # 记忆语言与选项语言可不同
                if option_mode == "en":
                    got, probability = run_case(memory, "en")
                else:
                    got, probability = run_case(memory, "zh")
                ok = got == expect
                hits += ok
                details.append("✓" if ok else "✗")
            tag = f"记忆{'英' if memory_mode == 'en' else '中'}+选项{'英' if option_mode == 'en' else '中'}"
            print(f"  {tag:16s} {hits}/{len(MEMORIES)}   {''.join(details)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
