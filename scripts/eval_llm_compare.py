"""对比：System One 模型（laya）vs 公司网关上的通用大模型。

目的：laya 的短板是语义泛化和跨语言。公司网关（sm-ai.exeaiagent.com:5600）
上还有 qwen3.8-max、doubao-seed-2-0-pro 等通用大模型。测它们在同一批用例上的表现，
判断「laya 初筛 + 大模型复核」这条路是否值得走。

用法：
    set JEV_REMOTE_TOKEN=...        # 从 data/.jev-token 读
    python scripts/eval_llm_compare.py --base http://sm-ai.exeaiagent.com:5600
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

NONE_KEY = "以上都不是"
PROJECTS = {
    "星巴克课程数据修复": "修复星巴克课程学习数据的重复计数和派生字段空值问题，涉及课程进度与可见性",
    "安踏AI陪练一期": "12月前完成陪练功能上线，覆盖销售话术训练，涉及评分算法与话术库",
    "福耀库存同步联调": "库存字段映射与增量同步，解决门店库存对账差异",
}

# 只测 laya 失败的用例（语义泛化 + 跨语言 + 负例），这些才是差距所在
# 真值用「可接受答案集合」：同一个项目的中英文写法都算对
CASES = [
    ("泛化·话术训练", {"安踏AI陪练一期"},
     "标题：销售话术训练效果不理想的排查\n摘要：门店反馈练完没有反馈，检查了打分逻辑和题库配置，调整后效果正常"),
    ("泛化·重复统计", {"星巴克课程数据修复", "Starbucks Course Data Fix"},
     "标题：学员学习记录被重复统计的问题定位\n摘要：线上反馈同一名学员的学时被算了两次，另外部分字段读出来是空的"),
    ("跨语言·英记忆中选项", {"星巴克课程数据修复", "Starbucks Course Data Fix"},
     "Title: Starbucks course data visibility fix\nSummary: Diagnose why two users' course learning data is not visible in Starbucks course summary tables"),
    ("跨语言·中记忆英选项", {"星巴克课程数据修复", "Starbucks Course Data Fix"},
     "标题：星巴克课程数据可见性修复\n摘要：修复星巴克课程学习数据重复计数与派生字段空值问题"),
    ("负例·待办回滚", {NONE_KEY},
     "标题：星巴克待办适配改动回滚\n摘要：保持待办原有历史行为，回滚新增的未完成类型适配"),
    ("负例·DNS", {NONE_KEY},
     "标题：公司内网 DNS 解析异常处理\n摘要：修复内网域名解析超时，调整上游配置"),
]

MODELS = ["qwen3.8-max", "doubao-seed-2-0-pro", "glm-5.3", "deepseek-v4.1-flash-1017"]


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask_llm(base: str, token: str, model: str, text: str) -> tuple[str, float]:
    """通用模型走 chat/completions，用 JSON 约束输出。目标是拿到「选了哪个 + 把握多大」。"""
    import urllib.request

    options = list(PROJECTS) + [NONE_KEY]
    system = (
        "你是记忆归属判定器。根据给定记忆，判断它属于哪个项目。\n"
        f"候选项目：\n" + "\n".join(f"- {k}：{v}" for k, v in PROJECTS.items()) +
        f"\n- {NONE_KEY}：不属于以上任何项目\n\n"
        "只输出 JSON：{\"project\": \"候选名之一\", \"confidence\": 0到1的小数}"
    )
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": text}],
        "temperature": 0,
        "max_tokens": 2000,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{base.rstrip('/')}/v1/chat/completions", data=body, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=120) as response:
        data = json.loads(response.read().decode("utf-8"))
    content = (data["choices"][0]["message"].get("content") or "").strip()
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end <= start:
        return "", 0.0
    try:
        parsed = json.loads(content[start:end + 1])
    except ValueError:
        return "", 0.0
    name = str(parsed.get("project") or "").strip()
    try:
        conf = float(parsed.get("confidence") or 0)
    except (TypeError, ValueError):
        conf = 0.0
    # 归一化：模型可能返回英文名
    if name not in options:
        lowered = name.lower()
        for option in options:
            if option.lower() in lowered or lowered in option.lower():
                name = option
                break
    return name, conf


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--models", default=",".join(MODELS))
    args = parser.parse_args()

    token = read_token()
    if not token:
        print("缺少 token", file=sys.stderr)
        return 2
    models = [m.strip() for m in args.models.split(",") if m.strip()]

    print(f"端点 {args.base}")
    print(f"对比 {len(models)} 个通用模型 × {len(CASES)} 个 laya 失败用例\n")

    summary: dict[str, dict] = {}
    for model in models:
        print(f"=== {model} ===")
        hits = 0
        lat = []
        for label, accepted, text in CASES:
            started = time.time()
            try:
                name, conf = ask_llm(args.base, token, model, text)
            except urllib.error.HTTPError as exc:
                print(f"  [HTTP {exc.code}] {label}")
                continue
            except Exception as exc:                          # noqa: BLE001
                print(f"  [ERR] {label} {type(exc).__name__}")
                continue
            lat.append(time.time() - started)
            ok = name in accepted
            hits += ok
            mark = "✓" if ok else "✗"
            print(f"  {mark} {label:22s} 判={name[:16]:18s} 置信={conf:.2f} "
                  f"应属={'/'.join(sorted(accepted))[:20]}")
        rate = hits / len(CASES)
        summary[model] = {"hits": hits, "rate": rate,
                          "lat": sorted(lat)[len(lat) // 2] if lat else 0}
        print(f"  准确率 {hits}/{len(CASES)} = {rate:.0%}"
              f"  延迟中位 {summary[model]['lat']:.2f}s\n")

    print("=== 汇总（这批是 laya 判错的用例，越高越好）===")
    for model, row in sorted(summary.items(), key=lambda kv: -kv[1]["rate"]):
        print(f"  {model:26s} {row['hits']}/{len(CASES)} = {row['rate']:.0%}"
              f"   延迟 {row['lat']:.2f}s")
    print("\n参考：laya 在这 6 条上只对 0 条（全部落 inbox）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
