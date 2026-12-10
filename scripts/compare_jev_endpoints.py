"""对比两个 Jev 端点：本机 sidecar vs 公司部署。

同一批用例、同一份 payload，分别打到两个端点，并排看结论和置信度差异。
用途：确认「本地镜像的模型是不是有问题」，或者两边其实是同一个模型。

    python scripts/compare_jev_endpoints.py --remote-url http://192.168.30.100:8000
    # token 从环境变量 JEV_REMOTE_TOKEN 或 --remote-token 读；
    # 也可以放在 data/.jev-token 文件里（避免粘贴到聊天被脱敏）

不传 --remote-url 时只跑本地，作为基线记录。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.paths import ROOT                                       # noqa: E402

LOCAL_URL = "http://127.0.0.1:8788"
TOKEN_FILE = ROOT / "data" / ".jev-token"

# 官方示例 + 我们的真实场景，覆盖 choice/score/noul 三种原语
CASES = [
    ("官方示例·英文重复扣款", {
        "state": {"body": "我三月份的账单被重复扣款了，请今天退还这笔重复费用，否则我们要取消订阅。"},
        "questions": {
            "department": {"type": "choice", "instructions": "这个问题应该由哪个部门处理？",
                           "criteria": {"billing": "账单、付款、退款",
                                        "technical": "故障、宕机、系统错误",
                                        "sales": "价格、新合同、套餐升级"}},
            "urgency": {"type": "score", "instructions": "这个问题有多紧急？",
                        "criteria": ["不紧急", "尽快处理", "阻塞或关键截止时间"]},
            "refund_requested": {"type": "noul", "instructions": "用户是否明确要求退款？"},
        },
    }),
    ("中文·安踏陪练写简称", {
        "state": {"title": "安踏陪练一期上线复盘",
                  "summary": "12月上线后的复盘，话术训练效果与评分算法表现"},
        "questions": {
            "project": {"type": "choice", "instructions": "这条工程记忆属于哪个项目？",
                        "criteria": {
                            "anta-peilian-01": "安踏AI陪练一期：12月前完成陪练功能上线，覆盖销售话术训练，涉及评分算法与话术库",
                            "fuyao-inventory-01": "福耀库存同步联调：库存字段映射与增量同步，解决门店对账差异",
                            "none": "不属于以上任何项目"}},
        },
    }),
    ("中文·只写业务黑话", {
        "state": {"title": "销售话术训练的评分算法调优",
                  "summary": "陪练上线前调整评分算法参数，改善训练效果"},
        "questions": {
            "project": {"type": "choice", "instructions": "这条工程记忆属于哪个项目？",
                        "criteria": {
                            "anta-peilian-01": "安踏AI陪练一期：12月前完成陪练功能上线，覆盖销售话术训练，涉及评分算法与话术库",
                            "fuyao-inventory-01": "福耀库存同步联调：库存字段映射与增量同步，解决门店对账差异",
                            "none": "不属于以上任何项目"}},
        },
    }),
    ("中文·字面高度重叠", {
        "state": {"title": "星巴克课程数据可见性修复",
                  "summary": "修复星巴克课程学习数据重复计数与派生字段空值问题"},
        "questions": {
            "project": {"type": "choice", "instructions": "这条工程记忆属于哪个项目？",
                        "criteria": {
                            "sbux-course-fix": "星巴克课程数据修复：修复课程学习数据重复计数和派生字段空值问题",
                            "anta-peilian-01": "安踏AI陪练一期：12月前完成陪练功能上线",
                            "none": "不属于以上任何项目"}},
        },
    }),
    ("中文·完全无关", {
        "state": {"title": "PostgreSQL 连接池调优",
                  "summary": "调整连接池大小与超时参数，解决高峰期等待"},
        "questions": {
            "project": {"type": "choice", "instructions": "这条工程记忆属于哪个项目？",
                        "criteria": {
                            "sbux-course-fix": "星巴克课程数据修复：修复课程学习数据重复计数",
                            "anta-peilian-01": "安踏AI陪练一期：12月前完成陪练功能上线",
                            "none": "不属于以上任何项目"}},
        },
    }),
]

MODEL = "multilingual"


def call(base_url: str, token: str, payload: dict, timeout: float = 60) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{base_url.rstrip('/')}/v1/systemone",
                                     data=body, method="POST", headers=headers)
    started = time.time()
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    return {"data": data, "sec": time.time() - started}


def summarize(answers: dict) -> str:
    parts = []
    for name, answer in (answers or {}).items():
        kind = answer.get("type")
        if kind == "choice":
            probs = answer.get("probabilities") or {}
            top = sorted(probs.items(), key=lambda kv: -kv[1])[:2]
            parts.append(f"{name}={answer.get('choice')}"
                         f"({answer.get('answer_confidence', answer.get('confidence', 0)):.2f})"
                         f"[{' '.join(f'{k}:{v:.2f}' for k, v in top)}]")
        elif kind == "noul":
            parts.append(f"{name}={'是' if answer.get('noul', 0) >= 0.5 else '否'}"
                         f"({answer.get('noul', 0):.3f})")
        elif kind == "score":
            parts.append(f"{name}={answer.get('score', 0):.2f}")
    return "  ".join(parts)


def read_token(cli_token: str) -> str:
    if cli_token:
        return cli_token.strip()
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text(encoding="utf-8-sig").strip()
    return ""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--remote-url", default="", help="公司部署地址，留空则只跑本地")
    parser.add_argument("--remote-token", default="")
    parser.add_argument("--local-url", default=LOCAL_URL)
    args = parser.parse_args()

    remote_token = read_token(args.remote_token) if args.remote_url else ""
    if args.remote_url and not remote_token:
        print("缺少 token：用 --remote-token、环境变量 JEV_REMOTE_TOKEN，"
              f"或写入 {TOKEN_FILE}", file=sys.stderr)
        return 2

    for name, payload in CASES:
        payload = {**payload, "model": MODEL}
        print(f"\n=== {name} ===")
        try:
            local = call(args.local_url, "", payload)
            print(f"  本地 : {summarize(local['data'].get('answers'))}  ({local['sec']:.2f}s)")
        except Exception as exc:                                  # noqa: BLE001
            print(f"  本地 : 失败 {type(exc).__name__} {exc}")
        if not args.remote_url:
            continue
        try:
            remote = call(args.remote_url, remote_token, payload)
            print(f"  公司 : {summarize(remote['data'].get('answers'))}  ({remote['sec']:.2f}s)")
        except urllib.error.HTTPError as exc:
            detail = exc.read(200).decode("utf-8", "ignore")
            print(f"  公司 : HTTP {exc.code} {detail}")
        except Exception as exc:                                  # noqa: BLE001
            print(f"  公司 : 失败 {type(exc).__name__} {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
