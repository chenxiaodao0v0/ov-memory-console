"""我当考官：从真实记忆归纳 4 张项目卡片，用现有方案测匹配程度。

**真值来源**：我逐条读了记忆池里命中租户的记忆（scripts/dump_tenant_memories.py 的输出），
按「同一目标 + 同一批人 + 时间连续」把它们归到 4 次真实交付；归不准的（跨多个根因、
证据不足）直接踢出测试集，不猜。

**卡片描述用业务语言写**，不抄记忆标题 —— 否则等于把答案写进题目，测试就假了。
管理员在真实场景里也是先知道「要做什么交付」，再配项目卡片。

**测试集**
    正样本：每条记忆我确认属于某张卡片
    负样本：①同客户但不同工作（星巴克待办回滚）—— 最难，考的是「别被客户名带偏」
            ②无关的内部工具/其它主题记忆
    全部走现有流程：L1 预筛 → L2 Jev（名称键 Choice）→ 阈值 0.90/0.70 → 标签兜底
"""

from __future__ import annotations

import json
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402
from src.domain.tenantmem.project_service import (
    _tenant_aliases, decide_memory, jev_settings, provider_or_error,
)

# ---------- 我归纳的 4 张项目卡片 ----------
# 描述只写业务域语言（管理员视角），不引用任何一条记忆的标题
CARDS = [
    {"project_id": "sbux-null-field", "name": "星巴克课程空值字段治理",
     "goal": "修复课程学习明细表里账号类型、用户状态为空字符串导致的报表整行被过滤问题，"
             "需要量化影响范围、按桶分批安全回填、并建立增量补偿防止复发",
     "customers": ["星巴克"], "products": ["课程学习"]},
    {"project_id": "sbux-pass-status", "name": "星巴克课程通关状态修复",
     "goal": "排查学员已通关但汇总表显示未开始/未通过的不一致问题，定位增量同步窗口漏数据，"
             "修复历史数据并调整同步策略",
     "customers": ["星巴克"], "products": ["课程学习"]},
    {"project_id": "fuyao-doc", "name": "福耀改善提案数据文档交付",
     "goal": "为福耀改善提案业务产出可交付的数据文档：业务逻辑说明、字段明细、数据字典、"
             "ER 图、表清单，全部内容需与真实库表校验一致并输出 PDF 交付包",
     "customers": ["福耀"], "products": ["数据文档"]},
    {"project_id": "zgsh-duration", "name": "中国双汇学习时长数据修复",
     "goal": "修复学习时长报表数据失真问题，包括时长膨胀、零值回填、异常值清理，"
             "需在低配 PostgreSQL 实例上分批执行避免资源耗尽",
     "customers": ["中国双汇"], "products": ["课程学习"]},
]

# ---------- 正样本：我确认属于某张卡片的记忆（用文件名基名标注） ----------
BELONGS = {
    "sbux-null-field": [
        "starbucks_full_null_field_remediation",
        "starbucks_tenant_empty_field_full_remediation",
        "starbucks_learning_data_repair",
        "data-platform-starbucks派生字段空值批量修复",
        "星巴克空值清扫异常排查",
        "starbucks_course_data_visibility_fix",
    ],
    "sbux-pass-status": [
        "starbucks_course_pass_status_etl_bugfix",
        "starbucks_course_pass_status_missed_bug",
        "dsh_starbucks_pass_status_mismatch",
    ],
    "fuyao-doc": [
        "福耀改善提案数据字典生成",
        "fuyao_er_doc_preparation",
        "福耀改善提案交付缺陷修复",
        "福耀交付遗漏表补全",
        "福耀数据文档第四轮实测校验",
        "fuyao_schema_doc_complete_last_tables",
    ],
    "zgsh-duration": [
        "zgsh_watch_duration_data_repair",
        "zgsh_learning_duration_batch_remediation",
        "zgsh_learning_duration_outlier_cleanup",
        "zgsh_multi_org_backfill_block",
    ],
}

# 同客户但不同工作：必须判「不属于任何卡片」
HARD_NEGATIVES = [
    "TeamRD-星巴克待办适配改动回滚",
    "星巴克待办适配改动回滚",
]

# 模糊样本：跨多个根因或证据不足，踢出测试集不猜
EXCLUDE = [
    "starbucks_course_access_missing_diagnosis",
    "starbucks_learning_record_missing_inspection",
    "starbucks_etl_28day_outage_repair",
    "新租户课程学习etl验收流程",
]

POSITIVE_EXTRA_NEG = 8     # 额外抽多少条无关记忆作负样本


def basename(uri: str) -> str:
    name = uri.rsplit("/", 1)[-1]
    return name[:-3] if name.endswith(".md") else name


def clean_title(name: str) -> str:
    """去掉 data-platform- / TeamRD- 之类前缀，方便匹配。"""
    for prefix in ("data-platform-", "TeamRD-", "dsh_"):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def matches(name: str, wanted: str) -> bool:
    """文件名基名匹配：允许带前缀、允许隐私占位符插在中间。"""
    if name == wanted or clean_title(name) == clean_title(wanted):
        return True
    if "{{ov_privacy" in name:
        head = name.split("{{ov_privacy")[0]
        tail = name.split("}}")[-1] if "}}" in name else ""
        return bool(head) and wanted.startswith(head.rstrip("_-")) and tail in ("",) or \
            (head and tail and (head + tail.lstrip("_-")) == wanted)
    return False



def main() -> int:
    client = OVClient(load_config())
    settings = jev_settings()
    provider = provider_or_error()
    tenants = _tenant_aliases()
    try:
        provider.health()
    except Exception as exc:                                 # noqa: BLE001
        print(f"Jev 不可用：{exc}")
        return 2

    users = [str(u.get("user_id") or "") for u in client.users() if u.get("user_id")]
    pool: list[dict] = []
    seen: set[str] = set()
    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if not uri or uri in seen:
                continue
            seen.add(uri)
            pool.append({"user": user, "entry": entry, "uri": uri,
                         "name": basename(uri)})
    print(f"记忆池 {len(pool)} 条，卡片 {len(CARDS)} 张\n")

    # ---- 组装测试集 ----
    cases: list[dict] = []
    used: set[str] = set()
    for project_id, names in BELONGS.items():
        for wanted in names:
            found = [p for p in pool
                     if matches(p["name"], wanted) and p["uri"] not in used]
            if not found:
                print(f"  [缺] {project_id} 找不到记忆：{wanted}")
                continue
            item = found[0]
            used.add(item["uri"])
            cases.append({**item, "expect": project_id, "kind": "positive"})

    for wanted in HARD_NEGATIVES:
        found = [p for p in pool
                 if matches(p["name"], wanted) and p["uri"] not in used]
        if not found:
            continue
        item = found[0]
        used.add(item["uri"])
        cases.append({**item, "expect": "none", "kind": "same-tenant-negative"})

    excluded = {p["uri"] for p in pool
                if any(matches(p["name"], name) for name in EXCLUDE)}
    candidates = [p for p in pool
                  if p["uri"] not in used and p["uri"] not in excluded]
    random.seed(20261126)
    for item in random.sample(candidates, min(POSITIVE_EXTRA_NEG, len(candidates))):
        cases.append({**item, "expect": "none", "kind": "unrelated-negative"})

    print(f"测试集 {len(cases)} 条："
          f"正样本 {sum(1 for c in cases if c['kind'] == 'positive')}，"
          f"同客户负样本 {sum(1 for c in cases if c['kind'] == 'same-tenant-negative')}，"
          f"无关负样本 {sum(1 for c in cases if c['kind'] == 'unrelated-negative')}\n")

    # ---- 跑判定 ----
    rows = []
    for case in cases:
        try:
            body = client.read_content(case["user"], case["uri"])
        except OVError:
            continue
        feature = build_feature(case["entry"], body)
        # 直接走生产判定路径，避免 benchmark 自己复制一份逻辑（上一版就因此骗了自己）
        decision = decide_memory(feature, CARDS, provider, settings, tenants)
        probs = dict(decision.probabilities)
        got = (decision.project_id if decision.landing_kind == "project" else "none")
        expect = case["expect"]
        rows.append({**case, "got": got, "stage": decision.stage,
                     "p": decision.probability, "title": feature.title,
                     "narrowed": decision.narrowed, "jev": decision.jev_called,
                     "reason": decision.reason,
                     # 期望卡片在模型眼里的概率；负样本记 max(非 none 卡片概率)
                     "expect_prob": probs.get(expect, 0.0) if expect != "none"
                                    else max((v for k, v in probs.items() if k != "none"),
                                             default=0.0),
                     "card_probs": {k: round(v, 4) for k, v in probs.items()}})

    # ---- 指标 ----
    card_ids = {c["project_id"] for c in CARDS}
    tp = sum(1 for r in rows if r["expect"] != "none" and r["got"] == r["expect"])
    fp = sum(1 for r in rows if r["expect"] == "none" and r["got"] in card_ids)
    fp_wrong = sum(1 for r in rows if r["expect"] not in ("none",) and r["got"] in card_ids
                   and r["got"] != r["expect"])
    misroute = sum(1 for r in rows
                   if r["expect"] in card_ids and r["expect"] != "none"
                   and r["got"] == r["expect"])
    fn = sum(1 for r in rows if r["expect"] != "none" and r["got"] != r["expect"])

    print("=== 逐条结果 ===")
    for r in rows:
        mark = "✓" if r["got"] == r["expect"] else "✗"
        print(f"  {mark} [{r['kind'][:16]:16s}] 期望={r['expect']:18s} 判={r['got']:18s} "
              f"p={r['p']:.2f} 阶段={r['stage']:5s} 候选={r['narrowed']}")
        print(f"      {r['title'][:64]}")
        if r["got"] != r["expect"]:
            print(f"      理由: {r['reason'][:100]}")

    total_pos = sum(1 for r in rows if r["expect"] != "none")
    total_neg = sum(1 for r in rows if r["expect"] == "none")
    print(f"\n=== 指标（{len(rows)} 条）===")
    print(f"  正样本 {total_pos} 条：判对 {tp}（召回 {tp / max(total_pos, 1):.0%}）")
    print(f"  负样本 {total_neg} 条：误归 {fp}（误判率 {fp / max(total_neg, 1):.0%}）")
    if tp + fp:
        print(f"  整体精确率 {tp / (tp + fp):.0%}")
    print(f"  漏判（正样本判成 none）{fn} 条；判给错卡片 {fp_wrong} 条")

    print("\n=== 按卡片看召回 ===")
    for card in CARDS:
        pid = card["project_id"]
        sub = [r for r in rows if r["expect"] == pid]
        hit = sum(1 for r in sub if r["got"] == pid)
        print(f"  {card['name']:22s} {hit}/{len(sub)}")

    print("\n=== 阶段分布 ===")
    print(" ", dict(Counter(r["stage"] for r in rows)))
    print(f"  模型调用 {sum(1 for r in rows if r['jev'])} 次 / {len(rows)} 条")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "judge_test_result.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"cards": CARDS, "rows": [
            {k: v for k, v in r.items() if k not in ("entry",)} for r in rows]},
            handle, ensure_ascii=False, indent=2)
    print(f"\n明细已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
