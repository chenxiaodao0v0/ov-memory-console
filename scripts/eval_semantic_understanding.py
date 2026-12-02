"""语义理解能力专项测试：用「词重叠」作为控制变量。

核心思路：真正区分「语义理解」和「字面匹配」的是这两组对照

    低词重叠 + 同义  → 只有理解语义才能判对，字面匹配必错
    高词重叠 + 反义  → 只有理解语义才能判对，字面匹配必错

如果模型只在「高重叠 + 同义」上准，它就是字面匹配器；
如果「低重叠 + 同义」也准，说明它真的在做语义理解。

五个维度：
    A 同义改写（低重叠）     "这个方案行不通" / "这么干注定失败"
    B 同义改写（高重叠）     "他昨天买了一辆车" / "他昨日购入一部汽车"
    C 反义/否定（高重叠）     "这个方案可行" / "这个方案不可行"
    D 上下位 / 蕴含           "苹果是一种水果" / "水果包含苹果"
    E 指代消解                "小明把书给了小红，因为她要考试" —— 谁要考试？
    F 词序敏感                "狗咬人" / "人咬狗"

判定统一用 Choice（三选一：同义 / 相反 / 无关），因为已验证 Choice 比 Noul 有区分度。
E 和 F 用各自的选项。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.paths import ROOT                                       # noqa: E402

# ============ A/B/C：句对关系（同义 / 相反 / 无关） ============
REL_ZH = {"同义": "两句话表达同一个意思，只是换了说法",
          "相反": "两句话意思相反或相互否定",
          "无关": "两句话讲的是不同的事，既不重复也不矛盾"}
REL_EN = {"same": "The two sentences express the same meaning in different words",
          "opposite": "The two sentences mean the opposite, or one negates the other",
          "unrelated": "The two sentences are about different things"}

SENT_PAIRS = [
    # ---- A 低词重叠 + 同义（字面匹配必错）----
    ("A", "低重叠同义", "这个方案行不通", "这么干注定要失败", "同义"),
    ("A", "低重叠同义", "他来晚了", "他迟到了", "同义"),
    ("A", "低重叠同义", "这活儿太难了", "这件事相当有挑战", "同义"),
    ("A", "低重叠同义", "The plan will not work out.", "It is bound to fail.", "same"),
    ("A", "低重叠同义", "He arrived late.", "He was not on time.", "same"),
    # ---- B 高词重叠 + 同义 ----
    ("B", "高重叠同义", "他昨天买了一辆车", "他昨日购入一部汽车", "同义"),
    ("B", "高重叠同义", "这个价格太贵了", "这个价钱实在太高", "同义"),
    ("B", "高重叠同义", "He bought a car yesterday.", "He purchased a car yesterday.", "same"),
    # ---- C 高词重叠 + 反义（字面匹配必错）----
    ("C", "高重叠反义", "这个方案可行", "这个方案不可行", "相反"),
    ("C", "高重叠反义", "他同意这个决定", "他不同意这个决定", "相反"),
    ("C", "高重叠反义", "会议按时开始了", "会议没有按时开始", "相反"),
    ("C", "高重叠反义", "The plan is feasible.", "The plan is not feasible.", "opposite"),
    ("C", "高重叠反义", "He agreed with the decision.", "He disagreed with the decision.", "opposite"),
    # ---- 对照组：高重叠 + 无关（同客户名不同事）----
    ("X", "同词不同事", "星巴克课程数据修复完成", "星巴克会员积分规则调整", "无关"),
    ("X", "同词不同事", "Starbucks course data was repaired.", "Starbucks membership points were changed.", "unrelated"),
]

# ============ D 上下位 / 蕴含 ============
ENTAIL = {
    "criteria": {"蕴含": "如果第一句为真，第二句必然为真",
                 "矛盾": "如果第一句为真，第二句必然为假",
                 "无关": "第二句的真假无法由第一句推出"},
    "criteria_en": {"entailment": "If the first is true, the second must be true",
                    "contradiction": "If the first is true, the second must be false",
                    "neutral": "The first does not decide the second"},
    # 真值都取严格的逻辑蕴含/矛盾，不留「常识上说得通」的灰色地带
    "cases": [
        ("苹果是一种水果。\n水果包含苹果。", "蕴含", "zh"),
        ("所有鸟类都有羽毛。\n麻雀有羽毛。", "蕴含", "zh"),
        ("他有三台电脑。\n他至少有一台电脑。", "蕴含", "zh"),
        ("他至少有一台电脑。\n他有三台电脑。", "无关", "zh"),
        ("这家店周一休息。\n这家店周一营业。", "矛盾", "zh"),
        ("A dog is an animal.\nAn animal is a dog.", "neutral", "en"),
        ("He has three laptops.\nHe has at least one laptop.", "entailment", "en"),
        ("He has at least one laptop.\nHe has three laptops.", "neutral", "en"),
        ("All birds have feathers.\nSparrows have feathers.", "entailment", "en"),
        ("This shop is closed on Mondays.\nThis shop is open on Mondays.", "contradiction", "en"),
    ],
}

# ============ E 指代消解 ============
COREF = {
    "criteria": {"小明": "指小明这个人", "小红": "指小红这个人"},
    "question": "这句话里的「她」指的是谁？",
    "cases": [
        ("小明把书递给了小红，因为她明天要考试。", "小红"),
        ("小明批评了小红，因为他觉得她做错了。", "小明"),
        ("小红告诉小明，她下周要去北京。", "小红"),
    ],
}

# ============ F 词序敏感 ============
ORDER = {
    "criteria": {"相同": "两句话说的是同一件事", "不同": "两句话说的是不同的事"},
    "question": "这两句话说的是同一件事吗？",
    "cases": [
        ("狗咬人。\n人咬狗。", "不同"),
        ("小明借钱给小红。\n小红借钱给小明。", "不同"),
        ("猫追老鼠。\n老鼠追猫。", "不同"),
        ("我打了他。\n他打了我。", "不同"),
    ],
}


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


def ask(base: str, token: str, state: dict, criteria: dict,
        question: str) -> tuple[str, float]:
    payload = {"model": "laya-multilingual", "state": state,
               "questions": {"q": {"type": "choice", "instructions": question,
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
    print(f"端点 {args.base}\n")

    stats: dict[str, list[bool]] = defaultdict(list)

    # ---- A/B/C/X：句对关系 ----
    print("=" * 88)
    print("句对关系（同义 / 相反 / 无关）—— 词重叠是对照变量")
    print("=" * 88)
    print(f"{'组':4s} {'类型':12s} {'第一句':28s} {'第二句':28s} {'判定':>8s}")
    print("-" * 88)
    for group, kind, s1, s2, truth in SENT_PAIRS:
        is_zh = any("\u4e00" <= ch <= "\u9fff" for ch in s1)
        criteria = REL_ZH if is_zh else REL_EN
        question = "两句话是什么关系？" if is_zh else "What is the relation?"
        state = {"body": f"{s1}\n{s2}"}
        try:
            choice, conf = ask(args.base, token, state, criteria, question)
        except Exception as exc:                              # noqa: BLE001
            print(f"{group:4s} {kind:12s} ERR {type(exc).__name__}")
            continue
        ok = choice == truth
        stats[f"{group} {kind}"].append(ok)
        print(f"{group:4s} {kind:12s} {s1[:26]:28s} {s2[:26]:28s} "
              f"{'✓' if ok else '✗'}{choice[:6]:>7s}")

    # ---- D 蕴含 ----
    print("\n" + "=" * 88)
    print("上下位 / 蕴含")
    print("=" * 88)
    for text, truth, lang in ENTAIL["cases"]:
        criteria = ENTAIL["criteria"] if lang == "zh" else ENTAIL["criteria_en"]
        question = "两句话是什么关系？" if lang == "zh" else "What is the relation?"
        try:
            choice, conf = ask(args.base, token, {"body": text}, criteria, question)
        except Exception as exc:                              # noqa: BLE001
            print(f"  ERR {type(exc).__name__}")
            continue
        ok = choice == truth
        stats[f"D 蕴含"].append(ok)
        print(f"  {'✓' if ok else '✗'} {text.replace(chr(10), ' / ')[:60]:62s} "
              f"判={choice[:6]:8s} 真={truth}")

    # ---- E 指代消解 ----
    print("\n" + "=" * 88)
    print("指代消解（「她」指谁）")
    print("=" * 88)
    for text, truth in COREF["cases"]:
        try:
            choice, conf = ask(args.base, token, {"body": text},
                               COREF["criteria"], COREF["question"])
        except Exception as exc:                              # noqa: BLE001
            print(f"  ERR {type(exc).__name__}")
            continue
        ok = choice == truth
        stats["E 指代消解"].append(ok)
        print(f"  {'✓' if ok else '✗'} {text[:52]:54s} 判={choice[:6]:8s} 真={truth}")

    # ---- F 词序 ----
    print("\n" + "=" * 88)
    print("词序敏感（谁对谁做什么）")
    print("=" * 88)
    for text, truth in ORDER["cases"]:
        try:
            choice, conf = ask(args.base, token, {"body": text},
                               ORDER["criteria"], ORDER["question"])
        except Exception as exc:                              # noqa: BLE001
            print(f"  ERR {type(exc).__name__}")
            continue
        ok = choice == truth
        stats["F 词序"].append(ok)
        print(f"  {'✓' if ok else '✗'} {text.replace(chr(10), ' / ')[:52]:54s} "
              f"判={choice[:6]:8s} 真={truth}")

    print("\n" + "=" * 88)
    print("=== 汇总 ===")
    print("=" * 88)
    for key in sorted(stats):
        hits = sum(stats[key])
        total = len(stats[key])
        print(f"  {key:22s} {hits}/{total} = {hits / total:.0%}")
    allv = [v for vs in stats.values() for v in vs]
    print(f"  {'总计':22s} {sum(allv)}/{len(allv)} = {sum(allv) / len(allv):.0%}")

    print("\n=== 关键对照 ===")
    low = stats.get("A 低重叠同义", [])
    high = stats.get("B 高重叠同义", [])
    opp = stats.get("C 高重叠反义", [])
    if low and high:
        print(f"  低重叠同义 {sum(low)}/{len(low)}  vs  高重叠同义 {sum(high)}/{len(high)}")
        print("  → 若低重叠明显更差，说明它依赖字面词重叠，不是真语义理解")
    if opp:
        print(f"  高重叠反义 {sum(opp)}/{len(opp)}")
        print("  → 否定/反义若能判对，说明不是纯字面匹配")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
