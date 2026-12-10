"""通用能力评测：不用业务记忆，用标准 NLP 决策任务。

目的：判断 laya-multilingual（322M mmBERT encoder）的能力上限，
排除「我们的领域太特殊」这个可能。

五类任务，每类都有**明确真值**，可以直接算准确率：

    1 情感分类      三分类（正/负/中），标准任务
    2 意图分类      20 类 MASSIVE 风格（官方基准也测这个，报 0.451~0.783）
    3 文本蕴含      NLI 三分类（蕴含/矛盾/中立），官方报 XNLI 0.731~0.860
    4 主题分类      新闻主题，粗粒度
    5 逻辑推理      简单算术/因果，**encoder 理论上做不到**，用来测边界

每个任务再分中英文，看跨语言差异。

用法：
    set JEV_REMOTE_TOKEN=...
    python scripts/eval_general_capability.py
    python scripts/eval_general_capability.py --only 1,2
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


def read_token() -> str:
    env = str(os.environ.get("JEV_REMOTE_TOKEN") or "").strip()
    if env:
        return env
    path = ROOT / "data" / ".jev-token"
    return path.read_text(encoding="utf-8-sig").strip() if path.exists() else ""


# ============ 任务 1：情感分类（三分类） ============
SENTIMENT = {
    "criteria": {
        "positive": "Expressing satisfaction, praise, or a good experience",
        "negative": "Expressing dissatisfaction, complaint, or a bad experience",
        "neutral": "Stating facts without evaluation, or mixed feelings",
    },
    "criteria_zh": {
        "正面": "表达满意、赞扬或好的体验",
        "负面": "表达不满、抱怨或糟糕的体验",
        "中性": "陈述事实、不带评价，或褒贬都有",
    },
    "question": "What is the sentiment of this text?",
    "question_zh": "这段文本的情感是什么？",
    "cases": [
        ("The hotel room was spotless and the staff were incredibly helpful.", "positive"),
        ("Terrible service. Waited two hours and nobody apologized.", "negative"),
        ("The package arrived on Tuesday.", "neutral"),
        ("Not bad, but I expected better for the price.", "neutral"),
        ("Absolutely love it — best purchase I've made all year!", "positive"),
        ("这间酒店房间非常干净，服务员也特别热情。", "正面"),
        ("服务太差了，等了两个小时都没人道歉。", "负面"),
        ("包裹周二到的。", "中性"),
        ("还行吧，但这个价格我期待更高。", "中性"),
        ("太喜欢了，今年买得最值的一次！", "正面"),
    ],
}

# ============ 任务 2：意图分类（MASSIVE 风格 20 类） ============
INTENT = {
    "criteria": {
        "alarm_set": "Setting an alarm or reminder",
        "alarm_query": "Asking about an existing alarm",
        "weather_query": "Asking about weather",
        "play_music": "Playing music or audio",
        "calendar_set": "Creating a calendar event",
        "calendar_query": "Checking calendar",
        "email_send": "Sending an email",
        "email_query": "Checking email",
        "news_query": "Asking for news",
        "timer_set": "Setting a timer",
    },
    "question": "What is the user's intent?",
    "cases": [
        ("Set an alarm for 7am tomorrow", "alarm_set"),
        ("What time is my alarm set for?", "alarm_query"),
        ("Will it rain today?", "weather_query"),
        ("Play some jazz music", "play_music"),
        ("Add lunch with Sarah to my calendar on Friday", "calendar_set"),
        ("What do I have scheduled today?", "calendar_query"),
        ("Send an email to the team about the deadline", "email_send"),
        ("Do I have any unread emails?", "email_query"),
        ("What's the latest news?", "news_query"),
        ("Set a timer for 10 minutes", "timer_set"),
    ],
}

# ============ 任务 3：文本蕴含（NLI 三分类） ============
NLI = {
    "criteria": {
        "entailment": "The second sentence must be true if the first is true",
        "contradiction": "The second sentence must be false if the first is true",
        "neutral": "The second sentence may be true or false; the first doesn't decide",
    },
    "criteria_zh": {
        "entailment": "如果第一句为真，第二句必然为真",
        "contradiction": "如果第一句为真，第二句必然为假",
        "neutral": "第二句真假不定，第一句无法决定",
    },
    "question": "两句话是什么关系？",
    "question_zh": "两句话是什么关系？",
    "cases": [
        ("A man is playing a guitar on stage.\nA man is performing music.", "entailment"),
        ("A man is playing a guitar on stage.\nA man is sleeping.", "contradiction"),
        ("A man is playing a guitar on stage.\nThe man is famous.", "neutral"),
        ("The cat sat on the mat.\nAn animal is on a mat.", "entailment"),
        ("The cat sat on the mat.\nThe dog sat on the mat.", "contradiction"),
        ("The cat sat on the mat.\nThe cat is black.", "neutral"),
        ("她昨天去了北京。\n她昨天出门了。", "entailment"),
        ("她昨天去了北京。\n她昨天一直在家。", "contradiction"),
        ("她昨天去了北京。\n她坐飞机去的。", "neutral"),
    ],
}

# ============ 任务 4：主题分类 ============
TOPIC = {
    "criteria": {
        "sports": "Athletic competitions, teams, matches, players",
        "technology": "Software, hardware, internet, gadgets",
        "finance": "Markets, stocks, economy, money",
        "health": "Medicine, illness, fitness, nutrition",
        "politics": "Elections, government, policy, diplomacy",
    },
    "criteria_zh": {
        "sports": "体育比赛、球队、赛事、运动员",
        "technology": "软件、硬件、互联网、数码产品",
        "finance": "金融市场、股票、经济、货币",
        "health": "医疗、疾病、健身、营养",
        "politics": "选举、政府、政策、外交",
    },
    "question": "What is the main topic?",
    "question_zh": "这段文本的主题是什么？",
    "cases": [
        ("The Lakers beat the Celtics 112-98 last night.", "sports"),
        ("Apple released a new chip with 30% faster performance.", "technology"),
        ("The central bank raised interest rates by 25 basis points.", "finance"),
        ("New study links daily walking to lower heart disease risk.", "health"),
        ("Parliament passed the budget bill after a long debate.", "politics"),
        ("昨晚湖人以112比98战胜凯尔特人。", "sports"),
        ("苹果发布新芯片，性能提升30%。", "technology"),
        ("央行宣布加息25个基点。", "finance"),
        ("新研究称每天步行可降低心脏病风险。", "health"),
        ("议会经过长时间辩论通过了预算法案。", "politics"),
    ],
}

# ============ 任务 5：逻辑/算术（encoder 边界） ============
LOGIC = {
    "criteria": {
        "true": "The statement is logically true",
        "false": "The statement is logically false",
    },
    "criteria_zh": {
        "true": "这个陈述在逻辑上为真",
        "false": "这个陈述在逻辑上为假",
    },
    "question": "Is this statement true?",
    "question_zh": "这个陈述在逻辑上为真吗？",
    "cases": [
        ("If it rains, the ground gets wet. It rained. So the ground is wet.", "true"),
        ("If it rains, the ground gets wet. The ground is wet. So it rained.", "false"),
        ("All birds can fly. Penguins are birds. So penguins can fly.", "true"),
        ("12 + 15 = 27", "true"),
        ("12 + 15 = 28", "false"),
        ("Three people share a pizza equally. Each gets more than half.", "false"),
        ("如果下雨，地面会湿。下雨了。所以地面是湿的。", "true"),
        ("如果下雨，地面会湿。地面湿了。所以下过雨。", "false"),
        ("三个人平均分一张披萨，每人分到超过一半。", "false"),
    ],
}

TASKS = {
    "1": ("情感分类", SENTIMENT),
    "2": ("意图分类", INTENT),
    "3": "文本蕴含",
    "4": ("主题分类", TOPIC),
    "5": ("逻辑推理（边界）", LOGIC),
}


def call(base: str, token: str, model: str, state: dict, criteria: dict,
         question: str) -> tuple[str, float]:
    payload = {"model": model, "state": state,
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


def run_task(base: str, token: str, model: str, name: str, spec: dict) -> dict:
    """一个任务内按语言分组统计。"""
    stats: dict[str, list[bool]] = defaultdict(list)
    confs: list[float] = []
    print(f"\n=== {name} ===")
    for text, truth in spec["cases"]:
        is_zh = any("\u4e00" <= ch <= "\u9fff" for ch in text)
        lang = "zh" if is_zh else "en"
        criteria = spec["criteria_zh"] if is_zh else spec["criteria"]
        question = spec["question_zh"] if is_zh else spec["question"]
        # 句子对任务：用换行分隔两句
        state = {"body": text}
        try:
            choice, conf = call(base, token, model, state, criteria, question)
        except Exception as exc:                              # noqa: BLE001
            print(f"  [ERR] {text[:40]} {type(exc).__name__}")
            stats[lang].append(False)
            continue
        ok = choice == truth
        stats[lang].append(ok)
        confs.append(conf)
        mark = "✓" if ok else "✗"
        print(f"  {mark} [{lang}] {text[:44]:46s} 判={choice[:12]:14s} 真={truth[:12]:14s} c={conf:.2f}")
    total = sum(len(v) for v in stats.values())
    hits = sum(sum(v) for v in stats.values())
    print(f"  小计 {hits}/{total} = {hits / max(total, 1):.0%}"
          + "".join(f"  {k} {sum(v)}/{len(v)}" for k, v in sorted(stats.items())))
    return {"name": name, "hits": hits, "total": total,
            "by_lang": {k: [sum(v), len(v)] for k, v in stats.items()},
            "avg_conf": sum(confs) / len(confs) if confs else 0}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://sm-ai.exeaiagent.com:5600")
    parser.add_argument("--model", default="laya-multilingual")
    parser.add_argument("--only", default="", help="只跑某几个任务，如 1,2")
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    token = read_token()
    only = {x.strip() for x in args.only.split(",") if x.strip()}

    print(f"端点 {args.base}  模型 {args.model}")
    print("五类通用 NLP 决策任务，每类中英文各半，真值明确\n")

    task_specs = {
        "1": ("情感分类（三分类）", SENTIMENT),
        "2": ("意图分类（10 类）", INTENT),
        "3": ("文本蕴含（NLI 三分类）", NLI),
        "4": ("主题分类（5 类）", TOPIC),
        "5": ("逻辑推理（边界测试）", LOGIC),
    }
    results = []
    for key, (name, spec) in task_specs.items():
        if only and key not in only:
            continue
        results.append(run_task(args.base, token, args.model, name, spec))

    print("\n" + "=" * 64)
    print("=== 汇总 ===")
    print(f"{'任务':24s} {'准确率':>10s} {'英文':>10s} {'中文':>10s} {'平均置信':>10s}")
    print("-" * 68)
    grand_hits = grand_total = 0
    for row in results:
        bl = row["by_lang"]
        en = f"{bl['en'][0]}/{bl['en'][1]}" if "en" in bl else "—"
        zh = f"{bl['zh'][0]}/{bl['zh'][1]}" if "zh" in bl else "—"
        print(f"{row['name']:24s} {row['hits']}/{row['total']:>3} "
              f"{row['hits'] / max(row['total'], 1):>7.0%} {en:>10s} {zh:>10s} "
              f"{row['avg_conf']:>10.2f}")
        grand_hits += row["hits"]
        grand_total += row["total"]
    print("-" * 68)
    print(f"{'总计':24s} {grand_hits}/{grand_total} = "
          f"{grand_hits / max(grand_total, 1):.0%}")

    print("\n=== 参照：官方自报基准（router.py 文档）===")
    print("  MASSIVE 意图  en 0.657 / 非英 0.451   （本项目「意图分类」可对照）")
    print("  XNLI 语义推理 en 0.843 / 非英 0.731   （本项目「文本蕴含」可对照）")

    if args.out:
        from pathlib import Path
        Path(args.out).write_text(
            json.dumps({"url": args.base, "model": args.model, "results": results},
                       ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n明细已写入 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
