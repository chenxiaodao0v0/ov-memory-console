"""验证用户的心智模型：用「目标」判断「这条记忆是不是为实现这个项目」。

用户的原话：
    「我希望的是 jev 可以通过这个目标来判断某条记忆是不是为了实现这个项目；
     如果是的话，就归到这个项目」

这个任务形式有两种问法：
    A Choice：{项目名: 目标, 以上都不是: ...} → 从选项里选
    B Noul  ：这条记忆是不是为实现「目标」而做的工作？ → 是/否 + 概率

并行会话曾测出 Noul「饱和」（对任何候选都给 0.95+）。但那用的是**抽象卡片名**做判据。
本实验用**具体目标**做判据，看 Noul 是否仍然饱和。

需要正负样本才能真正评估：
    正样本 5 条 —— 确实属于「星巴克课程数据修复」
    负样本 5 条 —— 同客户不同工作（待办/会员）+ 完全无关（PG/DNS/内部工具）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, load_config                  # noqa: E402
from src.domain.tenantmem.project_service import collect_candidates  # noqa: E402
from src.domain.tenantmem.projects import list_projects             # noqa: E402
from src.paths import ROOT                                          # noqa: E402

NONE_KEY = "以上都不是"

# 三种「目标」写法，都写成「目标」而不是「技术特征清单」
GOALS = {
    "T1 现状（原文）": "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度与可见性",
    "T2 写成目标式": ("12月前让星巴克课程学习数据在报表里能完整看到："
                      "修复学时被重复计算、字段读出来是空的问题"),
    "T3 目标+范围界定": ("12月前让星巴克课程学习数据在报表里能完整看到："
                        "修复学时被重复计算、派生字段读出来是空的问题；"
                        "不包含待办、会员积分等其他业务线"),
}

# 负样本：手工构造，明确不属于「星巴克课程数据修复」
NEGATIVES = [
    ("负·待办回滚", {"title": "星巴克待办适配改动回滚",
                     "summary": "保持待办原有历史行为，不对 UNCOMPLETED 类型待办消息做额外处理"}),
    ("负·会员积分", {"title": "星巴克会员积分规则调整",
                     "summary": "调整会员积分累计规则，支持跨门店累积"}),
    ("负·PG调优", {"title": "PostgreSQL 连接池调优",
                   "summary": "调整连接池大小与超时参数，解决高峰期等待"}),
    ("负·DNS", {"title": "公司内网 DNS 解析异常处理",
                "summary": "修复内网域名解析超时，调整上游服务器配置"}),
    ("负·控制台前端", {"title": "控制台项目页卡片布局改造",
                       "summary": "把纵向列表改为横向小卡片网格排列"}),
]


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def post(base: str, token: str, questions: dict, state: dict) -> dict:
    payload = {"model": "laya-multilingual", "state": state,
               "questions": questions}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{base.rstrip('/')}/v1/systemone",
                                     data=body, method="POST", headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))["answers"]


def ask_choice(base: str, token: str, state: dict, goal: str,
               name: str) -> tuple[bool, float, float]:
    criteria = {name: goal, NONE_KEY: "不属于以上任何项目"}
    answers = post(base, token, {"q": {"type": "choice",
                                       "instructions": "这条工程记忆属于哪个项目？",
                                       "criteria": criteria}}, state)
    a = answers["q"]
    probs = a.get("probabilities") or {}
    conf = a.get("confidence")
    conf = float(conf) if isinstance(conf, (int, float)) else float(
        probs.get(a.get("choice"), 0) or 0)
    belong = a.get("choice") == name
    return belong, float(probs.get(name, 0) or 0), conf


def ask_noul(base: str, token: str, state: dict, goal: str) -> tuple[bool, float]:
    instructions = f"这条工程记忆是不是为了完成「{goal}」这项交付而做的工作？"
    answers = post(base, token, {"q": {"type": "noul",
                                       "instructions": instructions}}, state)
    value = float(answers["q"].get("noul") or 0)
    return value >= 0.5, value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    token = read_token()

    client = OVClient(load_config())
    key, _ = client.admin_key()
    projects = list_projects(client, key)
    target = next((p for p in projects if p["project_id"] == "sbux-course-fix"), None)
    if target is None:
        print("缺少项目 sbux-course-fix")
        return 1
    name = target.get("name") or target["project_id"]

    # 正样本：项目里已归集的记忆
    positives = []
    for item in collect_candidates(client, key, target, limit=args.limit):
        body = client.read_content(item["user"], item["entry"]["uri"])
        from src.domain.tenantmem.features import build_feature
        f = build_feature(item["entry"], body)
        state = {"title": f.title, "summary": (f.summary or "")[:200]}
        positives.append((f"正·{f.title[:20]}", state))

    samples = positives + NEGATIVES
    print(f"端点 {args.base}")
    print(f"项目「{name}」  正样本 {len(positives)} 条，负样本 {len(NEGATIVES)} 条\n")

    for gname, goal in GOALS.items():
        print("=" * 96)
        print(f"目标写法：{gname}")
        print(f"  {goal[:88]}")
        print("-" * 96)
        print(f"{'样本':26s} {'Choice':>18s} {'Noul':>14s}")
        c_hit = n_hit = 0
        c_conf = []
        n_vals = []
        for label, state in samples:
            is_pos = label.startswith("正")
            try:
                c_belong, c_p, c_conf_v = ask_choice(args.base, token, state, goal, name)
                n_belong, n_v = ask_noul(args.base, token, state, goal)
            except Exception as exc:                          # noqa: BLE001
                print(f"{label:26s} ERR {type(exc).__name__}")
                continue
            c_ok = c_belong == is_pos
            n_ok = n_belong == is_pos
            c_hit += c_ok
            n_hit += n_ok
            if is_pos:
                c_conf.append(c_conf_v)
            n_vals.append(n_v)
            print(f"{label:26s} {'✓' if c_ok else '✗'} p={c_p:.2f} c={c_conf_v:.2f}    "
                  f"{'✓' if n_ok else '✗'} n={n_v:.3f}")
        total = len(samples)
        print("-" * 96)
        print(f"  准确率  Choice {c_hit}/{total}    Noul {n_hit}/{total}")
        pos_n = [v for (lbl, _), v in zip(samples, n_vals) if lbl.startswith("正")]
        neg_n = [v for (lbl, _), v in zip(samples, n_vals) if not lbl.startswith("正")]
        if pos_n and neg_n:
            print(f"  Noul 正样本均值 {sum(pos_n) / len(pos_n):.3f}  "
                  f"负样本均值 {sum(neg_n) / len(neg_n):.3f}  "
                  f"（余量 {sum(pos_n) / len(pos_n) - sum(neg_n) / len(neg_n):+.3f}）")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
