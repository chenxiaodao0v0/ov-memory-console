"""找最优 state 截断点：100 / 200 / 300 / 500 / 800 字。

上一轮发现：
    state 1200 字时 state_tokens 卡在 732（上下文打满，超出部分被丢）
    200 字反而最好（精确描述下 0.83~0.89），600 字掉到 0.5，1200 字掉到 0.14

本实验细化拐点，并跑两轮验证稳定性。同时对比「截断头部」vs「头尾各取一半」，
因为关键信息可能在文末（比如「Reflect 禁止并行跑分桶脚本」这种结论）。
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
DESC = ("account_type、user_status 字段为空字符串，923 万行空值回填，"
        "课程学习明细表 d_repo_usr_course_learn_info_wash 派生字段治理")

LENGTHS = (100, 200, 300, 500, 800)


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
        return json.loads(response.read().decode("utf-8"))


def head_tail(text: str, limit: int) -> str:
    """头 60% + 尾 40%，尽量保住「背景」和「结论」两头。"""
    if len(text) <= limit:
        return text
    head = int(limit * 0.6)
    tail = limit - head
    return text[:head] + "\n…\n" + text[-tail:]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=2)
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
    criteria = {NAME: DESC, NONE_KEY: "不属于以上任何项目"}
    print(f"端点 {args.base}  记忆 {len(cands)} 条（都属于本项目）\n")

    # 三种策略 × 五个长度
    for rnd in range(1, args.rounds + 1):
        print(f"===== 第 {rnd} 轮 =====")
        for strategy in ("头部截断", "头60%+尾40%"):
            print(f"\n--- {strategy} ---")
            print("记忆".ljust(26) + "".join(f"{c}字".rjust(9) for c in LENGTHS))
            totals = [0] * len(LENGTHS)
            for item in cands:
                body = client.read_content(item["user"], item["entry"]["uri"])
                feature = build_feature(item["entry"], body)
                row = []
                for index, chars in enumerate(LENGTHS):
                    text = (body[:chars] if strategy == "头部截断"
                            else head_tail(body, chars))
                    state = {"title": feature.title, "summary": text}
                    try:
                        data = ask(args.base, token, state, criteria)
                    except Exception:                     # noqa: BLE001
                        row.append("ERR")
                        continue
                    answer = data["answers"]["q"]
                    choice = str(answer.get("choice") or "")
                    probs = answer.get("probabilities") or {}
                    p = max((v for k, v in probs.items() if k != NONE_KEY),
                            default=0.0)
                    ok = choice == NAME
                    totals[index] += ok
                    row.append(f"{'✓' if ok else '✗'}{p:.2f}")
                print(feature.title[:24].ljust(26) + "".join(c.rjust(9) for c in row))
            print("判定为项目".ljust(26) + "".join(
                f"{t}/{len(cands)}".rjust(9) for t in totals))
        if rnd < args.rounds:
            print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
