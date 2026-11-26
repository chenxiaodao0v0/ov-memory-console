"""验证：统一特征提取层对 Jev 的判定到底有没有贡献。

对比三种 state 打包方式（同一批真实记忆、同一个项目、同一个问句）：
  A 特征层摘要（features.extract_summary，按类别分派抽取）  ← 现状
  B 正文粗暴截断前 160 字（不用特征层，模拟「没做归一化」）
  C 只给标题（信息量最少）

判据：看「应该归入」和「不该归入」两组记忆的平均置信度差距（区分度）。
差距越大，说明这种打包方式越能让模型分辨，特征层就越有价值。
"""

import sys

sys.path.insert(0, ".")

from src.core.ovclient import OVClient, OVError, load_config
from src.domain.tenantmem.features import build_feature, extract_summary
from src.domain.tenantmem.project_service import (
    collect_candidates, jev_settings, provider_or_error,
)
from src.domain.tenantmem.projects import list_projects

PROJECT_ID = "sbux-course-fix"
# 粗真值：标题或 URI 里出现课程相关词，认为「应该归入本项目」
BELONG_WORDS = ("course", "课程", "learning", "学习")


def is_belong(feature) -> bool:
    text = f"{feature.title} {feature.uri}".lower()
    return any(word.lower() in text for word in BELONG_WORDS)


def main() -> int:
    client = OVClient(load_config())
    key, _ = client.admin_key()
    settings = jev_settings()
    provider = provider_or_error()

    projects = list_projects(client, key)
    target = next((p for p in projects if p["project_id"] == PROJECT_ID), None)
    if target is None:
        print(f"缺少项目 {PROJECT_ID}，先建一个再跑")
        return 1

    criteria = {
        PROJECT_ID: f"{target.get('name')}：{target.get('goal')}",
        "none": "不属于以上任何项目：其他客户的工作，或与具体项目无关的通用技术问题",
    }
    candidates = collect_candidates(client, key, target, limit=10)
    print(f"候选 {len(candidates)} 条，项目 {PROJECT_ID}\n")

    rows = []
    for item in candidates:
        feature = build_feature(item["entry"], item["body"])
        raw_head = "\n".join(
            line for line in item["body"].splitlines()
            if line.strip() and not line.startswith(("<!--", "#")))[:160]
        variants = {
            "A 特征层摘要": {"title": feature.title, "summary": feature.summary},
            "B 正文截断": {"title": feature.title, "summary": raw_head},
            "C 只给标题": {"title": feature.title},
        }
        scores = {}
        for label, state in variants.items():
            outcome = provider.ask_choice(state, "这条工程记忆属于哪个项目？", criteria)
            scores[label] = outcome.probability_of(PROJECT_ID)
        rows.append({
            "title": feature.title[:34],
            "belong": is_belong(feature),
            **{k: round(v, 3) for k, v in scores.items()},
        })

    header = f"{'标题':36s} {'归属':4s} {'A特征':>7s} {'B截断':>7s} {'C标题':>7s}"
    print(header)
    print("-" * len(header))
    for row in rows:
        print(f"{row['title']:36s} {'是' if row['belong'] else '否':4s} "
              f"{row['A 特征层摘要']:7.3f} {row['B 正文截断']:7.3f} {row['C 只给标题']:7.3f}")

    print("\n=== 区分度（应归属组均值 − 不应归属组均值）===")
    for label in ("A 特征层摘要", "B 正文截断", "C 只给标题"):
        belong = [r[label] for r in rows if r["belong"]]
        other = [r[label] for r in rows if not r["belong"]]
        mean_b = sum(belong) / len(belong) if belong else 0.0
        mean_o = sum(other) / len(other) if other else 0.0
        print(f"  {label:14s} 应归属 {mean_b:.3f}（{len(belong)}条）  "
              f"不应归属 {mean_o:.3f}（{len(other)}条）  差距 {mean_b - mean_o:+.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
