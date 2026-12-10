"""关键实验：state 长度对判定的影响，以及是否撞上 1024 token 上下文上限。

用户的质疑很合理：「是不是没把记忆全文给 Jev？」

但 laya 用的是 **mmBERT-base，上下文只有 1024 tokens**（router.py 文档写明的）。
中文 1 字约 1~1.5 token，所以大约 700~1000 汉字就满了。

本实验回答三件事：
    1 state 从 200 字加到 4000 字，准确率怎么变？拐点在哪？
    2 响应的 usage.state_tokens / truncated 字段是否暴露了截断？
    3 「给全文」到底是帮忙还是帮倒忙 —— 分「项目描述精确 / 模糊」两组看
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

# 两档项目描述
DESC = {
    "模糊（业务长句）": "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度与可见性",
    "精确（技术记号）": "account_type、user_status 字段为空字符串，923 万行空值回填，"
                       "课程学习明细表 d_repo_usr_course_learn_info_wash 派生字段治理",
}


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask(base: str, token: str, state: dict, criteria: dict) -> dict:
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
        data = json.loads(response.read().decode("utf-8"))
    return data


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

    cands = collect_candidates(client, key, target, limit=args.limit)
    print(f"端点 {args.base}")
    print(f"真实记忆 {len(cands)} 条\n")

    # 先看一条完整响应里的 usage，确认 truncated / state_tokens 字段
    print("=" * 78)
    print("第一步：看服务端如何报告 state 长度与截断")
    print("=" * 78)
    item = cands[0]
    body = client.read_content(item["user"], item["entry"]["uri"])
    feature = build_feature(item["entry"], body)
    print(f"  记忆标题：{feature.title}")
    print(f"  正文长度：{len(body)} 字\n")

    for chars in (200, 600, 1200, 2400, 4000):
        state = {"title": feature.title, "summary": body[:chars]}
        criteria = {NAME: DESC["模糊（业务长句）"], NONE_KEY: "不属于以上任何项目"}
        data = ask(args.base, token, state, criteria)
        usage = data.get("usage") or {}
        answer = data["answers"]["q"]
        probs = answer.get("probabilities") or {}
        p = max((v for k, v in probs.items() if k != NONE_KEY), default=0.0)
        print(f"  state {chars:>5d} 字 → state_tokens={usage.get('state_tokens'):>5} "
              f"truncated={usage.get('truncated')} "
              f"dropped={usage.get('state_tokens_dropped')} "
              f"项目概率={p:.3f}")

    # 第二步：两档描述 × 五种 state 长度，看准确率
    print("\n" + "=" * 78)
    print("第二步：两档描述 × 五种 state 长度（记忆都属于本项目，判对=选中项目）")
    print("=" * 78)
    lengths = (200, 600, 1200, 2400, 4000)
    for desc_name, desc_text in DESC.items():
        criteria = {NAME: desc_text, NONE_KEY: "不属于以上任何项目"}
        cells = []
        hits = 0
        for item in cands:
            body = client.read_content(item["user"], item["entry"]["uri"])
            feature = build_feature(item["entry"], body)
            row = []
            for chars in lengths:
                state = {"title": feature.title, "summary": body[:chars]}
                try:
                    data = ask(args.base, token, state, criteria)
                except Exception:                             # noqa: BLE001
                    row.append("ERR")
                    continue
                answer = data["answers"]["q"]
                choice = str(answer.get("choice") or "")
                probs = answer.get("probabilities") or {}
                p = max((v for k, v in probs.items() if k != NONE_KEY), default=0.0)
                if choice == NAME:
                    hits += 1
                row.append(f"{p:.2f}")
            cells.append((feature.title[:26], row))
        print(f"\n--- 描述：{desc_name} ---")
        print("记忆".ljust(28) + "".join(f"{c}字".rjust(10) for c in lengths))
        for title, row in cells:
            print(title.ljust(28) + "".join(c.rjust(10) for c in row))
        print(f"  合计判定为项目：{hits}/{len(cands) * len(lengths)} 次")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
