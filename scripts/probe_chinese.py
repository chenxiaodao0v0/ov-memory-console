"""排查：标题写了项目名但 L1 没命中，到底是 L1 的问题还是 Jev 判不出。

四个对照：
  A 标题含项目全名        → 测 L1 是否命中（纯离线，不看模型）
  B 标题含简称/别称       → L1 不命中，交给 Jev，看能否判对
  C 同一记忆，criteria 带英文锚点 vs 纯中文 → 量化「对中文友好程度」
  D 纯中文提问（Noul）vs 带英文锚点提问  → 同一件事的两种问法
"""

import sys

sys.path.insert(0, ".")

from src.domain.tenantmem.project_service import jev_settings, provider_or_error
from src.domain.tenantmem.semantic import (
    ProjectOption, build_criteria, build_state, decide, match_by_keyword,
)

PROJECTS = [
    ProjectOption("anta-peilian-01", "安踏AI陪练一期",
                  "12月前完成陪练功能上线，覆盖销售话术训练，涉及评分算法与话术库",
                  ("安踏",), ("AI陪练",)),
    ProjectOption("fuyao-inventory-01", "福耀库存同步联调",
                  "库存字段映射与增量同步联调，解决门店库存对账差异",
                  ("福耀",), ("库存同步",)),
]

CASES = {
    "A 标题含全名": {"title": "安踏AI陪练一期上线复盘",
                     "summary": "12月上线后的复盘，话术训练效果与评分算法表现"},
    "B 标题含简称": {"title": "陪练一期上线复盘",
                     "summary": "12月上线后的复盘，话术训练效果与评分算法表现"},
    "C 标题含业务词": {"title": "销售话术训练的评分算法调优",
                       "summary": "陪练功能上线前调整评分算法参数，改善训练效果"},
    "D 完全无关": {"title": "PostgreSQL 连接池调优",
                   "summary": "调整连接池大小与超时参数，解决高峰期等待"},
}




LADDER = [
    ("1 含项目全名", {"title": "安踏AI陪练一期上线复盘", "summary": "12月上线后的复盘"}),
    ("2 含客户名+产品", {"title": "安踏陪练一期上线复盘", "summary": "12月上线后的复盘"}),
    ("3 只含客户名", {"title": "安踏那边的一期复盘", "summary": "12月上线后的复盘"}),
    ("4 只含产品词", {"title": "陪练一期上线复盘", "summary": "12月上线后的复盘"}),
    ("5 只含目标用词", {"title": "销售话术训练的评分算法调优", "summary": "陪练上线前调参数"}),
    ("6 英文写法", {"title": "ANTA AI coaching phase 1 retro", "summary": "post-launch review"}),
    ("7 完全无关", {"title": "PostgreSQL 连接池调优", "summary": "调整池大小"}),
]


def ladder_test(provider, settings):
    print("\n=== 梯度测试：字面重叠程度 → Jev 判定 ===")
    for label, memory in LADDER:
        hit = match_by_keyword(memory, PROJECTS)
        if hit:
            print(f"  {label:14s} L1 命中（不调模型）→ {hit.project_id}")
            continue
        verdict = decide(memory, PROJECTS, provider, auto=settings["auto_threshold"],
                         review=settings["review_threshold"])
        outcome = provider.ask_choice(build_state(memory), "这条工程记忆属于哪个项目？",
                                      build_criteria(PROJECTS))
        probs = dict(outcome.probabilities)
        anta = probs.get("anta-peilian-01", 0)
        none = probs.get("none", 0)
        print(f"  {label:14s} → {verdict.decision:6s}  安踏={anta:.3f} none={none:.3f}")


def main() -> int:
    settings = jev_settings()
    provider = provider_or_error()

    print("=== A 组：L1 关键词定案（纯离线，不调模型）===")
    for name, memory in CASES.items():
        hit = match_by_keyword(memory, PROJECTS)
        print(f"  {name:14s} L1={'命中 ' + hit.project_id if hit else '不命中'}"
              f"{'（' + hit.matched + '）' if hit else ''}")

    print("\n=== B 组：L1 未命中的走 Jev，看能否判对 ===")
    for name, memory in CASES.items():
        if match_by_keyword(memory, PROJECTS):
            print(f"  {name:14s} 跳过（L1 已定案）")
            continue
        verdict = decide(memory, PROJECTS, provider,
                         auto=settings["auto_threshold"],
                         review=settings["review_threshold"])
        print(f"  {name:14s} → {verdict.project_id or 'none':20s} "
              f"p={verdict.probability:.3f} {verdict.decision}")

    print("\n=== C 组：同一记忆，criteria 带英文锚点 vs 纯中文 ===")
    memory = CASES["B 标题含简称"]
    with_alias = [
        ProjectOption("anta-peilian-01", "安踏AI陪练一期（ANTA）",
                      "12月前完成陪练功能上线，覆盖销售话术训练"),
        ProjectOption("fuyao-inventory-01", "福耀库存同步联调（Fuyao）",
                      "库存字段映射与增量同步联调"),
    ]
    for label, projects in (("纯中文描述", PROJECTS), ("带英文锚点", with_alias)):
        outcome = provider.ask_choice(build_state(memory), "这条工程记忆属于哪个项目？",
                                      build_criteria(projects))
        print(f"  {label:12s} choice={outcome.choice:20s} p={outcome.probability:.3f}")

    ladder_test(provider, settings)

    print("\n=== D 组：Noul 问同一个事实，纯中文 vs 带英文锚点 ===")
    for label, question in (
        ("纯中文提问", "这条记忆是否涉及客户安踏？"),
        ("带英文锚点", "这条记忆是否涉及客户安踏（ANTA，中国运动品牌）？"),
    ):
        value = provider.ask_noul(build_state(memory), question)
        print(f"  {label:12s} noul={value:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
