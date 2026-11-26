"""对比实验：确定性匹配 vs 语义模型判定。

背景：TypeSafe 官方 API 被公司 URL 过滤拦死；tokenrhythm 平台的 NeoHorse-Jev-4B
当前 key 无灰度权限。所以先用平台可用的最便宜模型代跑，验证"语义判定"这条路
本身值不值得接。等 Jev 灰度下来，只换 model 名，判据和统计口径不变。

实验设计（三组，共 30 条真实记忆）：
    A 组：标题或正文含「星巴克」—— 规则本来就能命中，用来测"一致性"
    B 组：标题和正文都不含 —— 应该判 no，用来测**误判率**（错归=泄漏，最要紧）
    C 组：标题不含、正文含 —— 规则靠 grep 弱召回，用来测"语义增益"

    TR_KEY=... python scripts/verify_semantic_match.py
    TR_KEY=... python scripts/verify_semantic_match.py --model qwen3.7-flash
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVClient, OVError, load_config        # noqa: E402
from src.domain.tenantmem.features import build_feature            # noqa: E402

ENDPOINT = "https://tokenrhythm.studio/v1/chat/completions"
TENANT = "星巴克"
ALIASES = ("星巴克", "starbucks", "sbux")
SAMPLE_PER_GROUP = 10

SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "belongs",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "belongs": {"type": "boolean"},
                "confidence": {"type": "number"},
                "reason": {"type": "string"},
            },
            "required": ["belongs", "confidence", "reason"],
            "additionalProperties": False,
        },
    },
}


def _hit(text: str) -> bool:
    low = (text or "").lower()
    return any(a.lower() in low for a in ALIASES)


def judge(key: str, model: str, feature, schema: bool = True) -> dict:
    """让模型判断这条记忆是否属于该租户。返回 {belongs, confidence, reason, latency}"""
    prompt = (
        f"判断下面这条工程记忆是否属于客户「{TENANT}」的项目工作。\n"
        f"属于=内容是这个客户的需求/缺陷/联调/交付；"
        f"不属于=其他客户，或虽是通用技术但与这个客户无关。\n"
        f"注意：正文里顺带提到客户名（比如做横向对比、举例子）不代表属于该客户。\n\n"
        f"标题：{feature.title}\n类别：{feature.category}\n"
        f"摘要：{feature.summary[:300]}\n"
        f"正文摘录：{feature.text[:1200]}\n"
    )
    body: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": "你是记忆归属判定器，只输出 JSON。"},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 2000,
        "temperature": 0,
    }
    if schema:
        body["response_format"] = SCHEMA
    req = urllib.request.Request(
        ENDPOINT, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "User-Agent": "ov-console"})
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            payload = json.load(resp)
        text = payload["choices"][0]["message"]["content"] or ""
    except urllib.error.HTTPError as exc:
        return {"error": f"HTTP {exc.code}: {exc.read(180).decode('utf-8', 'ignore')}"}
    except Exception as exc:                                    # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    latency = time.time() - started
    data = _parse(text)
    return {**data, "latency": latency, "raw": text[:120]}


def _parse(text: str) -> dict:
    """模型可能包 ```json 或带解释，尽量把 JSON 抠出来。"""
    cleaned = text.strip()
    if "```" in cleaned:
        cleaned = cleaned.split("```")[1]
        cleaned = cleaned.replace("json", "", 1).strip() if cleaned.lower().startswith("json") else cleaned
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(cleaned[start:end + 1])
            return {"belongs": bool(data.get("belongs")),
                    "confidence": float(data.get("confidence") or 0),
                    "reason": str(data.get("reason") or "")[:80]}
        except (ValueError, TypeError):
            pass
    return {"belongs": None, "confidence": 0, "reason": "", "parse_error": True}


def collect(client: OVClient, entries: list[dict]) -> tuple[list, list, list]:
    """按标题/正文是否含别名分成三组。"""
    group_a, group_b, group_c = [], [], []
    for entry in entries:
        try:
            body = client.read_content("alice", entry["uri"])
        except OVError:
            continue
        feature = build_feature(entry, body)
        title_hit = _hit(feature.title)
        body_hit = _hit(feature.text)
        if title_hit or body_hit:
            (group_a if title_hit else group_c).append(feature)
        else:
            group_b.append(feature)
        if (len(group_a) >= SAMPLE_PER_GROUP and len(group_b) >= SAMPLE_PER_GROUP
                and len(group_c) >= SAMPLE_PER_GROUP):
            break
    return group_a, group_b, group_c


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=os.environ.get("TR_MODEL", "glm-5.3-flash"))
    parser.add_argument("--no-schema", action="store_true")
    parser.add_argument("--limit", type=int, default=SAMPLE_PER_GROUP)
    args = parser.parse_args()

    key = os.environ.get("TR_KEY", "").strip()
    if not key:
        print("缺少 TR_KEY", file=sys.stderr)
        return 2

    client = OVClient(load_config())
    entries = client.list_memories("alice")
    print(f"扫描 {len(entries)} 条记忆，按别名分组…")
    a, b, c = collect(client, entries)
    groups = {"A 标题命中": a[:args.limit], "B 全不命中": b[:args.limit],
              "C 仅正文命中": c[:args.limit]}
    for name, items in groups.items():
        print(f"  {name}: {len(items)} 条")

    tasks = [(name, f) for name, items in groups.items() for f in items]
    # 推理模型单条 10-20 秒，串行跑 30 条要十分钟；并发 6 路压到一分钟级
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(
            lambda pair: judge(key, args.model, pair[1], schema=not args.no_schema), tasks))
    rows = [{"group": name, "title": f.title, **res}
            for (name, f), res in zip(tasks, results)]

    print(f"\n=== 模型 {args.model} 判定结果 ===")
    for row in rows:
        if row.get("error"):
            flag = "ERR"
        elif row.get("parse_error"):
            flag = "PARSE_FAIL"
        else:
            flag = "YES" if row["belongs"] else "no "
        print(f"  [{row['group'][0]}] {flag} conf={row.get('confidence', 0):.2f} "
              f"{row.get('latency', 0):.1f}s | {row['title'][:34]}")

    print("\n=== 汇总 ===")
    for name in groups:
        subset = [r for r in rows if r["group"] == name]
        if not subset:
            continue
        errors = [r for r in subset if r.get("error") or r.get("parse_error")]
        yes = [r for r in subset if r.get("belongs") is True]
        lats = [r["latency"] for r in subset if r.get("latency")]
        avg = sum(lats) / len(lats) if lats else 0
        print(f"  {name}: 判 YES {len(yes)}/{len(subset)} | 异常 {len(errors)} | 均延迟 {avg:.1f}s")
    print("\n判据：B 组误判 YES 越少越好（错归=泄漏）；C 组判 YES 越多越好（语义增益）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
