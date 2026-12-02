"""验证：criteria 的「键 + 描述」怎么写最好。

从真实请求体里发现两个问题：
    1 键和描述**重复**了（"星巴克课程数据修复" 出现两次）
    2 描述是长句（"修复…问题，涉及…"），冲淡了技术区分词
    3 只有 2 个选项（1 项目 + none）

同一批真实记忆，对比四种 criteria 写法：
    C0 现状：键=名称，描述="名称：长目标"
    C1 键=名称，描述=技术特征（不重复名称）
    C2 键=名称，描述=None（只靠名称）
    C3 键=名称+技术词，描述=None
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, load_config                  # noqa: E402
from src.domain.tenantmem.features import build_feature             # noqa: E402
from src.domain.tenantmem.project_service import collect_candidates  # noqa: E402
from src.domain.tenantmem.projects import list_projects             # noqa: E402

from src.paths import ROOT                                          # noqa: E402

NONE_KEY = "以上都不是"
NAME = "星巴克课程数据修复"
GOAL = "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度与可见性"

# 四种 criteria 写法
VARIANTS = {
    "C0 现状（键+重复描述）": {
        NAME: f"{NAME}：{GOAL}",
        NONE_KEY: "不属于以上任何项目",
    },
    "C1 描述=技术特征": {
        NAME: "account_type/user_status 字段为空、923 万行回填、课程学习明细表脏数据",
        NONE_KEY: "其他客户的工作，或与项目无关的通用技术问题",
    },
    "C2 描述=None": {
        NAME: None,
        NONE_KEY: "不属于以上任何项目",
    },
    "C3 键含技术词": {
        "星巴克课程空值字段治理（account_type/user_status 空值回填）": None,
        NONE_KEY: "不属于以上任何项目",
    },
}


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask(base: str, token: str, state: dict, criteria: dict) -> tuple[str, float, float]:
    payload = {"model": "laya-multilingual", "state": state,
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
    conf = float(conf) if isinstance(conf, (int, float)) else float(
        probs.get(choice, 0) or 0)
    # 项目概率：choice 是项目名之一（C3 的键不同）
    target_p = max((v for k, v in probs.items() if k != NONE_KEY), default=0.0)
    return choice, conf, float(target_p or 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--limit", type=int, default=6)
    args = parser.parse_args()
    token = read_token()

    client = OVClient(load_config())
    key, _ = client.admin_key()
    projects = list_projects(client, key)
    target = next((p for p in projects if p["project_id"] == "sbux-course-fix"), None)
    if target is None:
        print("缺少项目 sbux-course-fix")
        return 1

    cands = collect_candidates(client, key, target, limit=args.limit)
    print(f"端点 {args.base}")
    print(f"真实记忆 {len(cands)} 条（都属于「星巴克课程数据修复」项目）\n")

    names = list(VARIANTS)
    print("记忆".ljust(34) + "".join(n.split()[0].rjust(16) for n in names))
    print("-" * (34 + 16 * len(names)))

    stats = {n: 0 for n in names}
    confs = {n: [] for n in names}
    for item in cands:
        body = client.read_content(item["user"], item["entry"]["uri"])
        feature = build_feature(item["entry"], body)
        state = {"title": feature.title, "summary": (feature.summary or "")[:800]}
        cells = []
        for variant_name, criteria in VARIANTS.items():
            try:
                choice, conf, target_p = ask(args.base, token, state, criteria)
            except Exception as exc:                          # noqa: BLE001
                cells.append("[ERR]")
                continue
            is_project = choice != NONE_KEY
            stats[variant_name] += is_project
            confs[variant_name].append(conf)
            mark = "✓" if is_project else "✗"
            cells.append(f"{mark}{target_p:.2f}/{conf:.2f}")
        print(feature.title[:32].ljust(34) + "".join(c.rjust(16) for c in cells))

    print("-" * (34 + 16 * len(names)))
    print("判定为项目".ljust(34) + "".join(
        f"{stats[n]}/{len(cands)}".rjust(16) for n in names))
    print("平均置信".ljust(34) + "".join(
        f"{sum(confs[n]) / max(len(confs[n]), 1):.2f}".rjust(16) for n in names))

    print("\n（格式：✓/✗ 项目概率/confidence）")
    print("\n=== 结论 ===")
    for n in names:
        print(f"  {n:24s} 判对 {stats[n]}/{len(cands)}  "
              f"平均置信 {sum(confs[n]) / max(len(confs[n]), 1):.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
