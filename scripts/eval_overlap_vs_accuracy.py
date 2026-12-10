"""量化「词重叠率 → 准确率」的关系，给「语义理解」这件事一个可数的结论。

前面的定性结果：
    低重叠同义 2/5（40%）   高重叠同义 3/3（100%）   高重叠反义 5/5（100%）

本脚本把**词重叠率**算出来（按字 bigram 的 Jaccard），按区间分组统计准确率，
直接回答「它到底是在理解语义，还是在数共同的词」。

重叠率定义（对中文按字、对英文按词，都取 bigram 集合）：
    J = |A ∩ B| / |A ∪ B|
J=1 表示句子用词几乎一样，J 接近 0 表示换了完全不同的说法。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.paths import ROOT                                       # noqa: E402

REL_ZH = {"同义": "两句话表达同一个意思，只是换了说法",
          "相反": "两句话意思相反或相互否定",
          "无关": "两句话讲的是不同的事"}
REL_EN = {"same": "The two sentences express the same meaning in different words",
          "opposite": "The two sentences mean the opposite",
          "unrelated": "The two sentences are about different things"}

# 同义组：从「几乎同字」到「完全换说法」，跨度拉满
SYNONYMS = [
    ("这个方案可行", "这个方案可行", "同义"),
    ("他昨天买了一辆车", "他昨日购入一部汽车", "同义"),
    ("这个价格太贵了", "这个价钱实在太高", "同义"),
    ("他来晚了", "他迟到了", "同义"),
    ("他来晚了", "他到达时已经过了约定时间", "同义"),
    ("这个方案行不通", "这么干注定要失败", "同义"),
    ("这活儿太难了", "这件事相当有挑战", "同义"),
    ("他很生气", "他火冒三丈", "同义"),
    ("他很生气", "他情绪非常激动，脸色很难看", "同义"),
    ("孩子睡着了", "小朋友已经进入梦乡", "同义"),
    ("我们需要更多时间", "时间对我们来说不够用", "同义"),
    ("He bought a car yesterday.", "He purchased a car yesterday.", "same"),
    ("He arrived late.", "He was not on time.", "same"),
    ("The plan will not work out.", "It is bound to fail.", "same"),
    ("He is angry.", "He is furious.", "same"),
    ("We need more time.", "Our schedule is too tight.", "same"),
    ("The child fell asleep.", "The kid drifted off.", "same"),
]

# 反义组：只改一个否定词，考验「不只是数重叠」
ANTONYMS = [
    ("这个方案可行", "这个方案不可行", "相反"),
    ("他同意这个决定", "他不同意这个决定", "相反"),
    ("会议按时开始了", "会议没有按时开始", "相反"),
    ("这个价格可以接受", "这个价格无法接受", "相反"),
    ("The plan is feasible.", "The plan is not feasible.", "opposite"),
    ("He agreed with it.", "He disagreed with it.", "opposite"),
]

# 反例组：词重叠高但事情不同（应当判「无关」）
UNRELATED = [
    ("星巴克课程数据修复完成", "星巴克会员积分规则调整", "无关"),
    ("星巴克课程数据修复完成", "星巴克待办适配改动回滚", "无关"),
    ("福耀库存同步联调", "福耀改善提案文档交付", "无关"),
    ("Starbucks course data was repaired.", "Starbucks membership points were changed.", "unrelated"),
    ("Fuyao inventory sync", "Fuyao proposal document delivery", "unrelated"),
]


def bigrams(text: str) -> set[str]:
    """区分中英文：中文按字切 bigram，英文按词切 bigram。"""
    text = text.lower()
    if re.search(r"[\u4e00-\u9fff]", text):
        chars = re.sub(r"[^\u4e00-\u9fffa-z0-9]", "", text)
        return {chars[i:i + 2] for i in range(len(chars) - 1)}
    words = re.findall(r"[a-z0-9']+", text)
    return {f"{words[i]} {words[i + 1]}" for i in range(len(words) - 1)}


def overlap(a: str, b: str) -> float:
    sa, sb = bigrams(a), bigrams(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask(base: str, token: str, s1: str, s2: str) -> tuple[str, float]:
    is_zh = bool(re.search(r"[\u4e00-\u9fff]", s1))
    criteria = REL_ZH if is_zh else REL_EN
    payload = {"model": "laya-multilingual",
               "state": {"body": f"{s1}\n{s2}"},
               "questions": {"q": {"type": "choice",
                                   "instructions": "两句话是什么关系？" if is_zh
                                   else "What is the relation?",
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
    return choice, float(conf) if isinstance(conf, (int, float)) else float(
        probs.get(choice, 0) or 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    args = parser.parse_args()
    token = read_token()

    rows = []
    for group, items in (("同义", SYNONYMS), ("反义", ANTONYMS), ("无关", UNRELATED)):
        for s1, s2, truth in items:
            j = overlap(s1, s2)
            try:
                choice, conf = ask(args.base, token, s1, s2)
            except Exception as exc:                          # noqa: BLE001
                print(f"ERR {type(exc).__name__} {s1[:20]}")
                continue
            ok = choice == truth
            rows.append({"group": group, "s1": s1, "s2": s2, "truth": truth,
                         "choice": choice, "ok": ok, "jaccard": round(j, 3),
                         "conf": round(conf, 3)})

    print(f"端点 {args.base}  共 {len(rows)} 组\n")
    print(f"{'组':6s} {'重叠率':>7s} {'判定':4s} {'实得':>10s} {'真值':>8s}  第一句 / 第二句")
    print("-" * 96)
    for r in sorted(rows, key=lambda x: -x["jaccard"]):
        print(f"{r['group']:6s} {r['jaccard']:7.2f} {'✓' if r['ok'] else '✗':4s} "
              f"{r['choice'][:8]:>10s} {r['truth'][:6]:>8s}  "
              f"{r['s1'][:22]} / {r['s2'][:22]}")

    print("\n=== 按重叠率分档（同义组）===")
    buckets = {"J≥0.6（几乎同字）": [], "0.3≤J<0.6": [], "J<0.3（换了说法）": []}
    for r in rows:
        if r["group"] != "同义":
            continue
        if r["jaccard"] >= 0.6:
            buckets["J≥0.6（几乎同字）"].append(r["ok"])
        elif r["jaccard"] >= 0.3:
            buckets["0.3≤J<0.6"].append(r["ok"])
        else:
            buckets["J<0.3（换了说法）"].append(r["ok"])
    for name, vals in buckets.items():
        if vals:
            print(f"  {name:22s} {sum(vals)}/{len(vals)} = {sum(vals) / len(vals):.0%}")

    print("\n=== 按组 ===")
    for group in ("同义", "反义", "无关"):
        vals = [r["ok"] for r in rows if r["group"] == group]
        if vals:
            avg_j = sum(r["jaccard"] for r in rows if r["group"] == group) / len(vals)
            print(f"  {group:4s} {sum(vals)}/{len(vals)} = {sum(vals) / len(vals):.0%}"
                  f"   平均重叠率 {avg_j:.2f}")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "eval_semantic.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False, indent=2)
    print(f"\n明细：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
