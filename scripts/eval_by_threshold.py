"""按系统真实决策口径评测：不只看 choice，还要看概率落在哪个阈值区间。

**为什么需要这个口径**：之前按 `choice == none` 判对错，会把「低置信地勉强选了一个」
也算成误判。但在真实系统里，p=0.18 的选项根本不会被采用——它低于复核线 0.70，
会落进收件箱等人工确认。这是**安全行为**，不是错误。

真正危险的是「高置信误归」：p ≥ 0.90 却判给了不该给的项目。因为那会直接
把记忆写进错的客户目录，而目录带着 ACL。

所以按三段评估：
    auto    p ≥ 0.90        自动归集
    review  0.70 ≤ p < 0.90 归集但标记待复核
    inbox   p < 0.70        进收件箱等人工

指标：
    净收益  该归且 ≥0.90 的比例（自动化真正省下的人工）
    误归    不该归却 ≥0.90 的比例（这是事故，越低越好）
    待人工  该归但 <0.70 的比例（漏归，靠人工补）
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

AUTO = 0.90
REVIEW = 0.70
NONE_ZH = "以上都不是"
NONE_EN = "None of the above"

ZH = {
    "星巴克课程数据修复": "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度与可见性",
    "安踏AI陪练一期": "12月前完成陪练功能上线，覆盖销售话术训练，涉及评分算法与话术库",
    "福耀库存同步联调": "库存字段映射与增量同步，解决门店库存对账差异",
}
EN = {
    "Starbucks Course Data Fix": "Fix duplicate counting and empty derived fields of Starbucks course learning data, covering course progress and visibility",
    "ANTA AI Coaching Phase 1": "Launch AI coaching feature before December, covering sales script training, scoring algorithm and script library",
    "Fuyao Inventory Sync": "Map inventory fields and incremental sync, resolve store inventory reconciliation gaps",
}

# (用例名, 真值(空串=不属于任何项目), 语言, state)
CASES = [
    ("字面·星巴克", "星巴克课程数据修复", "zh",
     {"title": "星巴克课程数据可见性修复", "summary": "修复星巴克课程学习数据重复计数与派生字段空值问题"}),
    ("字面·安踏", "安踏AI陪练一期", "zh",
     {"title": "安踏AI陪练一期上线复盘", "summary": "12月上线后的复盘，话术训练效果与评分算法表现"}),
    ("字面·福耀", "福耀库存同步联调", "zh",
     {"title": "福耀库存字段映射联调", "summary": "完成库存字段映射与增量同步，解决门店对账差异"}),
    ("泛化·重复统计", "星巴克课程数据修复", "zh",
     {"title": "学员学习记录被重复统计的问题定位", "summary": "同一名学员的学时被算了两次，部分字段读出来是空的"}),
    ("泛化·话术训练", "安踏AI陪练一期", "zh",
     {"title": "销售话术训练效果不理想的排查", "summary": "门店反馈练完没有反馈，检查打分逻辑和题库配置"}),
    ("泛化·库存对不上", "福耀库存同步联调", "zh",
     {"title": "门店库存数和后台对不上", "summary": "实时库存与中台不一致，排查增量同步字段映射"}),
    ("负例·待办回滚", "", "zh",
     {"title": "星巴克待办适配改动回滚", "summary": "保持待办原有历史行为，回滚新增适配"}),
    ("负例·PG调优", "", "zh",
     {"title": "PostgreSQL 连接池调优", "summary": "调整连接池大小与超时参数"}),
    ("负例·DNS", "", "zh",
     {"title": "公司内网 DNS 解析异常处理", "summary": "修复内网域名解析超时，调整上游配置"}),
    ("英文·星巴克", "Starbucks Course Data Fix", "en",
     {"title": "Starbucks course data visibility fix",
      "summary": "Diagnose why two users' course learning data is not visible in Starbucks course summary tables"}),
    ("英文·福耀", "Fuyao Inventory Sync", "en",
     {"title": "Fuyao inventory field mapping integration",
      "summary": "Completed inventory field mapping and incremental sync, resolved store reconciliation"}),
    ("英文·安踏", "ANTA AI Coaching Phase 1", "en",
     {"title": "ANTA AI coaching phase 1 launch retro",
      "summary": "Retro after December launch, sales script training effectiveness"}),
    ("跨语言·英记忆中选项", "星巴克课程数据修复", "zh",
     {"title": "Starbucks course data visibility fix",
      "summary": "Diagnose why two users' course learning data is not visible in Starbucks course summary tables"}),
    ("跨语言·中记忆英选项", "Starbucks Course Data Fix", "en",
     {"title": "星巴克课程数据可见性修复", "summary": "修复星巴克课程学习数据重复计数与派生字段空值问题"}),
]


def call(url: str, token: str, model: str, state: dict, lang: str) -> dict:
    table = ZH if lang == "zh" else EN
    criteria = dict(table)
    criteria[NONE_ZH if lang == "zh" else NONE_EN] = (
        "不属于以上任何项目" if lang == "zh" else "Not any of the above")
    payload = {"model": model, "state": state,
               "questions": {"p": {
                   "type": "choice",
                   "instructions": ("这条工程记忆属于哪个项目？" if lang == "zh"
                                    else "Which project does this engineering memory belong to?"),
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
    print(f"端点 {url}\n模型 {model}\n阈值 auto≥{AUTO} review≥{REVIEW}\n")

    should = []       # 该归的
    shouldnt = []     # 不该归的
    lat = []
    for label, truth, lang, state in CASES:
        started = time.time()
        try:
            data = call(url, token, model, state, lang)
        except urllib.error.HTTPError as exc:
            print(f"  [HTTP {exc.code}] {label}")
            continue
        except Exception as exc:                              # noqa: BLE001
            print(f"  [ERR] {label} {type(exc).__name__}")
            continue
        lat.append(time.time() - started)
        answer = data["answers"]["p"]
        probs = answer.get("probabilities") or {}
        choice = str(answer.get("choice") or "")
        none_key = NONE_ZH if lang == "zh" else NONE_EN
        # 选中项是 none 就没有归属；否则取该项目的概率
        p = 0.0 if choice == none_key else float(probs.get(choice, 0.0))
        hit = (choice == truth) if truth else (choice == none_key)
        band = "auto" if p >= AUTO else ("review" if p >= REVIEW else "inbox")
        record = {"label": label, "truth": truth or "(不归属)", "choice": choice,
                  "p": round(p, 3), "band": band, "hit": hit}
        (should if truth else shouldnt).append(record)
        mark = "✓" if hit else "✗"
        print(f"  {mark} {label:20s} p={p:.2f} [{band:6s}] "
              f"判={choice[:16]:18s} 真值={record['truth'][:16]}")

    n_should = max(len(should), 1)
    n_shouldnt = max(len(shouldnt), 1)

    auto_hit = sum(1 for r in should if r["p"] >= AUTO and r["hit"])
    auto_wrong = sum(1 for r in should if r["p"] >= AUTO and not r["hit"])
    review_hit = sum(1 for r in should if REVIEW <= r["p"] < AUTO and r["hit"])
    inbox_lost = sum(1 for r in should if r["p"] < REVIEW)
    auto_bad = sum(1 for r in shouldnt if r["p"] >= AUTO)
    review_bad = sum(1 for r in shouldnt if REVIEW <= r["p"] < AUTO)

    print("\n=== 按阈值口径评估（分母 = 全部该归/不该归用例）===")
    print(f"  该归用例 {len(should)} 条，不该归用例 {len(shouldnt)} 条")
    print(f"  净收益（auto 且判对）      {auto_hit}/{n_should} = {auto_hit / n_should:.0%}")
    print(f"  自动但判错                 {auto_wrong}/{n_should} = {auto_wrong / n_should:.0%}")
    print(f"  需复核（review 且判对）     {review_hit}/{n_should} = {review_hit / n_should:.0%}")
    print(f"  漏归（落 inbox）           {inbox_lost}/{n_should} = {inbox_lost / n_should:.0%}")
    print(f"  ★误归（不该归却 auto）     {auto_bad}/{n_shouldnt} = {auto_bad / n_shouldnt:.0%}")
    print(f"  不该归却需复核             {review_bad}/{n_shouldnt} = {review_bad / n_shouldnt:.0%}")

    if lat:
        lat.sort()
        print(f"\n延迟 中位 {lat[len(lat) // 2] * 1000:.0f}ms  "
              f"p95 {lat[max(0, int(len(lat) * 0.95) - 1)] * 1000:.0f}ms")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "eval_bands.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"url": url, "model": model, "should": should,
                   "shouldnt": shouldnt}, handle, ensure_ascii=False, indent=2)
    print(f"明细：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
