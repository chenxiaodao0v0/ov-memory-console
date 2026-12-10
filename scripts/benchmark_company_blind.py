"""公司环境盲测：卡片由人工读过样本后写，在**未读过的记忆**上测。

协议：
    1. 每个聚类只读 2 条（company_clusters.py 的 train），据此写卡片描述
    2. 测试只从 held（剩余未读）里抽
    3. 抽掉「同时命中多个聚类」的模糊样本，避免真值本身脏
    4. 负样本从「不命中任何聚类」的记忆里随机抽
    5. 只用生成式大模型，看命中率

    python scripts/benchmark_company_blind.py --per-cluster 4 --negatives 10
"""

from __future__ import annotations

import argparse
import io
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
from src.paths import ROOT                                               # noqa: E402

INVENTORY = os.path.join(os.environ.get("USERPROFILE", ""), ".openviking", "key-inventory.md")
BODY_LIMIT = 4000
WORKERS = 6
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)

# 聚类正则（与 company_clusters.py 保持一致）
CLUSTER_PATTERNS = [
    ("peil", r"peil|陪练"),
    ("team-console", r"team[-_]?console"),
    ("dsh", r"\bdsh\b|dsh[_-]|_dsh"),
    ("voice", r"voice"),
    ("file-service", r"exe[-_]?file[-_]?service|file_service|filemanager|file[-_]?manager"),
]

# 卡片：只凭读过的 2 条样本 + 对产品的常识写，业务语言描述
CARDS = [
    {"project_id": "peil", "name": "职慧AI陪练产品",
     "goal": "AI 陪练产品的建设与交付：陪练服务部署与回归验证、陪练使用时长纳入学习/在线时长体系、"
             "以及对外投标材料中的产品架构呈现"},
    {"project_id": "team-console", "name": "团队记忆控制台联调验证",
     "goal": "核对团队控制台与业务库的报表口径：时长指标两侧差异归因、报表与明细对账、"
             "链路表结构与去重规则梳理"},
    {"project_id": "dsh", "name": "DSH 桌面客户端使用与配置",
     "goal": "DeepSeek Harness 桌面客户端的本地环境维护：模型供应商配置、插件安装与 profile 管理、"
             "网关接入、日志与重启问题排查"},
    {"project_id": "voice", "name": "语音能力接入",
     "goal": "语音识别与语音合成能力接入：客户端支持、语音网关转发与容错策略、真实语音链路验证"},
    {"project_id": "file-service", "name": "exe-file-service 文件服务",
     "goal": "Spring Boot 文件服务：文件记录与对象存储（多云 provider）、STS 凭证、图片变体，"
             "含构建验证、checkstyle 与架构梳理"},
]

SYSTEM = """你是工程记忆归档助手。判断一条工作记忆属于哪个项目。

「项目」是团队的一项具体工作方向。只能从给定项目里选，或判 none。
只输出 JSON：{"project_id": "...", "confidence": 0.0, "reason": "不超过30字"}
"""


def company_root_key() -> str:
    env = str(os.environ.get("OV_COMPANY_ROOT_KEY") or "").strip()
    if env:
        return env
    text = io.open(INVENTORY, encoding="utf-8").read()
    start = text.find("## 二、Root API Key")
    block = text[start:text.find("## 三、", start)]
    found = re.search(r"```\s*\n\s*([A-Za-z0-9_\-]{20,})\s*\n", block)
    if not found:
        raise SystemExit("解析不到公司 root key")
    return found.group(1).strip()


def matched_clusters(title: str) -> list[str]:
    return [name for name, pattern in CLUSTER_PATTERNS if re.search(pattern, title, re.I)]


def cards_block() -> str:
    lines = [f"- id: {c['project_id']}\n  名称：{c['name']}\n  目标：{c['goal']}" for c in CARDS]
    lines.append("- id: none\n  名称：不属于以上任何一项工作")
    return "\n".join(lines)


def build_prompt(title: str, body: str, mode: str) -> str:
    text = re.sub(r"\s+", " ", body or "")
    content = text[:BODY_LIMIT] if mode == "full" else ""
    parts = [f"【候选项目】\n{cards_block()}", f"【待判定记忆】\n标题：{title}"]
    if content:
        parts.append(f"正文：\n{content}")
    parts.append("请输出 JSON。")
    return "\n\n".join(parts)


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
    pid = str(data.get("project_id") or "").strip()
    try:
        conf = float(data.get("confidence") or 0.0)
    except (TypeError, ValueError):
        conf = 0.0
    if pid not in {c["project_id"] for c in CARDS} | {"none"}:
        return None
    return pid, max(0.0, min(1.0, conf))


def judge(settings, title: str, body: str, mode: str) -> dict:
    started = time.time()
    try:
        reply = _chat([{"role": "system", "content": SYSTEM},
                       {"role": "user", "content": build_prompt(title, body, mode)}],
                      settings, timeout=120)
    except Exception as exc:                                 # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:60]}",
                "sec": time.time() - started}
    parsed = parse(reply)
    if parsed is None:
        return {"ok": False, "error": "解析失败", "raw": (reply or "")[:120],
                "sec": time.time() - started}
    return {"ok": True, "project_id": parsed[0], "confidence": parsed[1],
            "raw": (reply or "")[:200], "sec": time.time() - started}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-cluster", type=int, default=4)
    parser.add_argument("--negatives", type=int, default=10)
    parser.add_argument("--seed", type=int, default=20261126)
    args = parser.parse_args()

    settings = vlm_settings()
    if not settings.get("api_key"):
        print("没有生成式模型通道")
        return 2
    print(f"模型 {settings.get('model')}\n")

    from dataclasses import replace

    os.environ["OV_ROOT_KEY"] = company_root_key()
    config = replace(load_config(),
                     server_url="https://intra-dev-openviking-memory.exexm.com",
                     account_id="default")
    client = OVClient(config)

    # 全量盘点：只留「唯一命中单个聚类」和「不命中任何聚类」的
    users = [str(u.get("user_id") or "") for u in client.users() if u.get("user_id")]
    single: dict[str, list[dict]] = {}
    outside: list[dict] = []
    for user in users:
        try:
            entries = client.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if not uri:
                continue
            name = uri.rsplit("/", 1)[-1]
            if name.endswith(".md"):
                name = name[:-3]
            hits = matched_clusters(name)
            item = {"user": user, "uri": uri, "title": name,
                    "category": str(entry.get("category") or "")}
            if len(hits) == 1:
                single.setdefault(hits[0], []).append(item)
            elif not hits:
                outside.append(item)
    print("唯一命中聚类的条数:", {k: len(v) for k, v in single.items()})
    print("不命中任何聚类:", len(outside))

    # 排除训练样本（company_clusters.json 里读过的那 2 条）
    train_uris: set[str] = set()
    try:
        saved = json.loads((ROOT / "data" / "company_clusters.json").read_text(encoding="utf-8"))
        for items in (saved.get("train") or {}).values():
            for item in items:
                train_uris.add(item["uri"])
    except Exception:                                        # noqa: BLE001
        pass
    print(f"排除训练样本 {len(train_uris)} 条\n")

    random.seed(args.seed)
    cases: list[dict] = []
    for card in CARDS:
        pid = card["project_id"]
        pool = [i for i in single.get(pid, []) if i["uri"] not in train_uris]
        picked = random.sample(pool, min(args.per_cluster, len(pool)))
        cases += [{**item, "expect": pid} for item in picked]
    cases += [{**item, "expect": "none"}
              for item in random.sample(outside, min(args.negatives, len(outside)))]
    print(f"测试集 {len(cases)} 条：正 {sum(1 for c in cases if c['expect'] != 'none')}，"
          f"负 {sum(1 for c in cases if c['expect'] == 'none')}\n")

    # 取正文
    for case in cases:
        try:
            case["body"] = client.read_content(case["user"], case["uri"])
        except OVError:
            case["body"] = ""

    results: dict[str, list[dict]] = {}
    for mode, label in (("full", "全文"), ("title", "仅标题")):
        print(f"跑「{label}」…")
        started = time.time()
        with ThreadPoolExecutor(max_workers=WORKERS) as pool_exec:
            outcomes = list(pool_exec.map(
                lambda c: judge(settings, c["title"], c["body"], mode), cases))
        elapsed = time.time() - started
        rows = [{"expect": c["expect"], "title": c["title"], "category": c["category"],
                 **o} for c, o in zip(cases, outcomes)]
        results[label] = rows
        print(f"  完成 {elapsed:.1f}s，失败 {sum(1 for r in rows if not r.get('ok'))} 条")

    print("\n" + "=" * 74)
    for label, rows in results.items():
        ok_rows = [r for r in rows if r.get("ok")]
        pos = [r for r in ok_rows if r["expect"] != "none"]
        neg = [r for r in ok_rows if r["expect"] == "none"]
        hit = sum(1 for r in pos if r["project_id"] == r["expect"])
        wrong = sum(1 for r in pos if r["project_id"] not in ("none", r["expect"]))
        missed = sum(1 for r in pos if r["project_id"] == "none")
        fp = sum(1 for r in neg if r["project_id"] != "none")
        recall = hit / max(len(pos), 1)
        precision = hit / max(hit + fp, 1)
        f1 = 2 * precision * recall / max(precision + recall, 1e-9)
        print(f"{label:6s} 命中率 {hit}/{len(pos)}={recall:.0%}　"
              f"精确 {precision:.0%}　F1 {f1:.2f}")
        print(f"       判错卡片 {wrong}　判 none {missed}　负样本误归 {fp}/{len(neg)}")
        print("       分卡片命中：", end="")
        for card in CARDS:
            pid = card["project_id"]
            sub = [r for r in pos if r["expect"] == pid]
            h = sum(1 for r in sub if r["project_id"] == pid)
            print(f"{pid}={h}/{len(sub)} ", end="")
        print()
    print("=" * 74)

    print("\n=== 全文模式逐条 ===")
    for row in results["全文"]:
        if not row.get("ok"):
            print(f"  ! 失败 {row['title'][:44]}  {row.get('error')}")
            continue
        ok = "✓" if row["project_id"] == row["expect"] else "✗"
        print(f"  {ok} 期望={row['expect']:14s} 判={row['project_id']:14s} "
              f"conf={row['confidence']:.2f}  {row['title'][:40]}")
        if ok == "✗":
            print(f"      理由: {(row.get('raw') or '')[:110]}")

    out = ROOT / "data" / "benchmark_company_blind.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
