"""实验：只用生成式大模型判项目归属。

对比 Jev 的结论（同客户相似项目 0/9、全文 state 精确率崩到 38%），
看生成式大模型能不能做到。

两种输入：
    G1 标题+摘要（与 Jev 公平对比）
    G2 全文（生成式模型的优势：能读完整内容）

模型：走控制台已有的 compose.vlm_settings()（内网 doubao），不引入新依赖。
"""

from __future__ import annotations

import json
import os
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config              # noqa: E402
from src.domain.compose import _chat, vlm_settings                       # noqa: E402
from src.domain.tenantmem.features import build_feature                  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from judge_benchmark import BELONGS, CARDS, EXCLUDE, HARD_NEGATIVES, basename, matches  # noqa: E402

# 送进模型的正文上限：生成式模型能吃很多，但也别把整篇 SQL 都塞进去
BODY_LIMIT = 4000
WORKERS = 6
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)

SYSTEM = """你是工程记忆归档助手。任务：判断一条工作记忆属于哪个项目。

「项目」的定义：一次有始有终的交付 —— 同一个目标、同一批人、时间连续。
同一客户名下可能同时有多个项目，必须靠**具体技术内容**区分，不能只看客户名。

规则：
1. 只能从给定项目里选，或判 none
2. 必须给出 0~1 的置信度，反映你的把握
3. 只输出 JSON：{"project_id": "...", "confidence": 0.0, "reason": "不超过30字"}
"""


def cards_block() -> str:
    lines = []
    for card in CARDS:
        lines.append(f"- id: {card['project_id']}\n  名称：{card['name']}\n  目标：{card['goal']}")
    lines.append("- id: none\n  名称：不属于以上任何项目")
    return "\n".join(lines)


def build_prompt(feature, mode: str) -> str:
    if mode == "G1":
        body = f"标题：{feature.title}\n摘要：{feature.summary}"
    else:
        body = (f"标题：{feature.title}\n摘要：{feature.summary}\n\n"
                f"正文：\n{(feature.text or '')[:BODY_LIMIT]}")
    return (f"【项目候选】\n{cards_block()}\n\n【待判定记忆】\n{body}\n\n"
            f"请输出 JSON。")


def parse(text: str) -> tuple[str, float] | None:
    raw = (text or "").strip()
    fenced = _FENCE.search(raw)
    if fenced:
        raw = fenced.group(1)
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError:
        return None
    project_id = str(data.get("project_id") or "").strip()
    try:
        confidence = float(data.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    if project_id not in {c["project_id"] for c in CARDS} | {"none"}:
        return None
    return project_id, max(0.0, min(1.0, confidence))


def judge(settings, feature, mode: str) -> dict:
    started = time.time()
    try:
        reply = _chat([{"role": "system", "content": SYSTEM},
                       {"role": "user", "content": build_prompt(feature, mode)}],
                      settings, timeout=120)
    except Exception as exc:                                 # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:60]}",
                "sec": time.time() - started}
    parsed = parse(reply)
    if parsed is None:
        return {"ok": False, "error": "解析失败", "raw": (reply or "")[:120],
                "sec": time.time() - started}
    return {"ok": True, "project_id": parsed[0], "confidence": parsed[1],
            "sec": time.time() - started}


def main() -> int:
    client = OVClient(load_config())
    settings = vlm_settings()
    if not settings.get("api_key"):
        print("没有可用的生成式模型通道")
        return 2
    print(f"模型 {settings.get('model')} @ {settings.get('api_base')}\n")

    # 组装测试集（与 judge_benchmark 一致）
    users = [str(u.get("user_id") or "") for u in client.users() if u.get("user_id")]
    pool, seen = [], set()
    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if not uri or uri in seen:
                continue
            seen.add(uri)
            pool.append({"user": user, "entry": entry, "uri": uri, "name": basename(uri)})

    cases, used = [], set()
    for project_id, names in BELONGS.items():
        for wanted in names:
            found = [p for p in pool if matches(p["name"], wanted) and p["uri"] not in used]
            if found:
                used.add(found[0]["uri"])
                cases.append({**found[0], "expect": project_id, "kind": "pos"})
    for wanted in HARD_NEGATIVES:
        found = [p for p in pool if matches(p["name"], wanted) and p["uri"] not in used]
        if found:
            used.add(found[0]["uri"])
            cases.append({**found[0], "expect": "none", "kind": "neg-same"})
    excluded = {p["uri"] for p in pool if any(matches(p["name"], n) for n in EXCLUDE)}
    rest = [p for p in pool if p["uri"] not in used and p["uri"] not in excluded]
    random.seed(20261126)
    for item in random.sample(rest, 8):
        cases.append({**item, "expect": "none", "kind": "neg-unrel"})

    for case in cases:
        try:
            body = client.read_content(case["user"], case["uri"])
        except OVError:
            body = ""
        case["feature"] = build_feature(case["entry"], body)

    print(f"测试集 {len(cases)} 条（正 {sum(1 for c in cases if c['expect'] != 'none')}，"
          f"负 {sum(1 for c in cases if c['expect'] == 'none')}）")

    results: dict[str, list[dict]] = {}
    for mode, label in (("G1", "G1 标题+摘要"), ("G2", "G2 全文")):
        print(f"\n跑 {label}（并发 {WORKERS}）…")
        started = time.time()
        with ThreadPoolExecutor(max_workers=WORKERS) as pool_exec:
            outcomes = list(pool_exec.map(lambda c: judge(settings, c["feature"], mode), cases))
        elapsed = time.time() - started
        rows = []
        for case, outcome in zip(cases, outcomes):
            rows.append({"expect": case["expect"], "kind": case["kind"],
                         "title": case["feature"].title, **outcome})
        results[label] = rows
        failed = sum(1 for r in rows if not r.get("ok"))
        print(f"  完成，耗时 {elapsed:.1f}s，失败 {failed} 条")

    print("\n" + "=" * 76)
    print(f"{'方案':14s} {'阈值':>5s} {'召回':>6s} {'精确':>6s} {'F1':>5s} {'误归':>6s} {'解析失败':>8s}")
    print("-" * 76)
    for label, rows in results.items():
        ok_rows = [r for r in rows if r.get("ok")]
        pos = [r for r in ok_rows if r["expect"] != "none"]
        neg = [r for r in ok_rows if r["expect"] == "none"]
        best = None
        for threshold in [x / 100 for x in range(40, 96, 5)]:
            tp = sum(1 for r in pos if r["project_id"] == r["expect"]
                     and r["confidence"] >= threshold)
            fp = sum(1 for r in neg if r["project_id"] != "none"
                     and r["confidence"] >= threshold)
            recall = tp / max(len(pos), 1)
            precision = tp / max(tp + fp, 1)
            f1 = 2 * precision * recall / max(precision + recall, 1e-9)
            if best is None or f1 > best[0]:
                best = (f1, threshold, recall, precision, tp, fp)
        bad = sum(1 for r in rows if not r.get("ok"))
        print(f"{label:14s} {best[1]:5.2f} {best[2]:6.0%} {best[3]:6.0%} "
              f"{best[0]:5.2f} {best[5]:6d} {bad:8d}")
        # 不看阈值，直接看「模型自己判的项目对不对」
        hit = sum(1 for r in pos if r["project_id"] == r["expect"])
        wrong = sum(1 for r in pos if r["project_id"] not in ("none", r["expect"]))
        missed = sum(1 for r in pos if r["project_id"] == "none")
        fpos = sum(1 for r in neg if r["project_id"] != "none")
        print(f"{'':14s} 不看阈值：正样本判对 {hit}/{len(pos)}，判错卡片 {wrong}，"
              f"判 none {missed}；负样本误归 {fpos}/{len(neg)}")
    print("=" * 76)

    print("\n=== G2 全文：逐条（星巴克重点看）===")
    for row in results["G2 全文"]:
        if row["expect"].startswith("sbux") or row["expect"] == "none":
            if not row.get("ok"):
                print(f"  ! 失败 {row['title'][:40]}  {row.get('error')}")
                continue
            ok = "✓" if row["project_id"] == row["expect"] else "✗"
            print(f"  {ok} 期望={row['expect']:18s} 判={row['project_id']:18s} "
                  f"conf={row['confidence']:.2f}  {row['title'][:34]}")
            if ok == "✗":
                print(f"      理由: {row.get('reason', '')[:80]}")

    avg = [r["sec"] for rows in results.values() for r in rows if r.get("ok")]
    if avg:
        avg.sort()
        print(f"\n延迟：中位 {avg[len(avg) // 2]:.1f}s  最慢 {avg[-1]:.1f}s（并发 {WORKERS}）")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "benchmark_genllm.json")
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(results, handle, ensure_ascii=False, indent=2)
    print(f"明细 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
