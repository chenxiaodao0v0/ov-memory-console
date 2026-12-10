"""genllm（豆包）分档线标定：正例 / 负例的 confidence 与判定结果分布。

正例：已经在项目记忆里的 145 条（来源 URI）——它们被人接受过，视为该项目的正样本。
负例：用户记忆里**不属于**这三个项目的那批（排除项目来源 URI），随机抽一批。
"""

import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, ".")

from src.core.ovclient import OVClient, OVError, load_config
from src.domain.tenantmem.features import build_feature
from src.domain.tenantmem.projects import MEMORY_SUBDIR, list_projects, project_uri
from src.domain.tenantmem.semantic import ProjectOption, genllm
from src.domain.tenantmem.project_service import jev_settings

SAMPLE_POS = 40
SAMPLE_NEG = 24
WORKERS = 6


def main() -> None:
    c = OVClient(load_config())
    ak, _ = c.admin_key()
    projects = list_projects(c, ak)
    settings = jev_settings()
    options = [ProjectOption(p["project_id"], p.get("name", ""), p.get("goal", ""),
                             tuple(p.get("customers") or ()),
                             tuple(p.get("products") or ()),
                             str(p.get("started_at") or ""), str(p.get("ended_at") or ""))
               for p in projects]
    print(f"  项目 {len(projects)} 个；auto={settings['auto_threshold']} "
          f"review={settings['review_threshold']} force_review={settings['force_review']}")

    # 1) 正例：项目记忆副本的 source URI
    positives: list[tuple[str, str]] = []
    all_sources: set[str] = set()
    for p in projects:
        folder = project_uri(p["project_id"], MEMORY_SUBDIR)
        try:
            nodes = [n for n in c.list_tree(ak, folder)
                     if isinstance(n, dict) and not n.get("isDir")]
        except OVError:
            continue
        for n in nodes:
            body = c.read_uri(ak, str(n.get("uri") or ""))
            src = re.search(r"source:\s*(\S+)", body)
            owner = re.search(r"owner:\s*(\S+)", body)
            if src and owner:
                all_sources.add(src.group(1))
                positives.append((p["project_id"], src.group(1), owner.group(1)))

    # 2) 负例：从用户记忆里抽，排除项目来源
    users = [str(u.get("user_id") or "") for u in c.users() if u.get("user_id")]
    pool: list[str] = []
    for user in users:
        try:
            entries = c.list_memories(user)
        except OVError:
            continue
        for entry in entries:
            uri = str(entry.get("uri") or "")
            if uri and uri not in all_sources and "/memories/trajectories/" not in uri:
                pool.append(uri)
    random.seed(7)
    negatives = random.sample(pool, min(SAMPLE_NEG, len(pool)))

    def read(uri: str) -> tuple[str, str] | None:
        m = re.match(r"viking://user/([^/]+)/", uri)
        if not m:
            return None
        try:
            return uri, c.read_content(m.group(1), uri)
        except OVError:
            return None

    def judge(item: tuple[str, str, str]) -> tuple[str, str, float]:
        label, uri, user = item
        got = read(uri)
        if got is None:
            return label, "", 0.0
        feature = build_feature({"uri": uri, "user_id": user}, got[1])
        verdict = genllm.judge(feature.match_input(), options,
                               force_review=False,
                               auto=settings["auto_threshold"],
                               review=settings["review_threshold"])
        return label, verdict.project_id, float(verdict.probability or 0.0)

    pos_sample = random.sample(positives, min(SAMPLE_POS, len(positives)))
    with ThreadPoolExecutor(max_workers=WORKERS) as pool_exec:
        pos_rows = list(pool_exec.map(judge, pos_sample))
        neg_rows = list(pool_exec.map(judge, [(f"neg:{i}", uri, "") for i, uri in enumerate(negatives)]))

    correct = sum(1 for label, got, _ in pos_rows if got == label)
    wrong = [(label, got, conf) for label, got, conf in pos_rows if got and got != label]
    dropped = [(label, conf) for label, got, conf in pos_rows if not got]
    landed_neg = [(label, got, conf) for label, got, conf in neg_rows if got]

    def dist(values: list[float]) -> str:
        if not values:
            return "（无）"
        values = sorted(values)
        pick = lambda q: values[min(len(values) - 1, int(q * (len(values) - 1)))]      # noqa: E731
        return (f"min {values[0]:.2f} / p10 {pick(0.1):.2f} / p50 {pick(0.5):.2f} / "
                f"p90 {pick(0.9):.2f} / max {values[-1]:.2f}")

    print(f"\n  正例 {len(pos_rows)} 条：判对 {correct}，判错 {len(wrong)}，判 none {len(dropped)}")
    print(f"    正例 confidence 分布: {dist([c for _, g, c in pos_rows if g])}")
    print(f"  负例 {len(neg_rows)} 条：被误归 {len(landed_neg)} 条")
    print(f"    负例 confidence 分布（全部）: {dist([c for _, _, c in neg_rows])}")
    if landed_neg:
        print(f"    误归样本 confidence: {[round(c, 2) for _, _, c in landed_neg]}")
    for label, got, conf in wrong[:5]:
        print(f"    判错样本: 期望 {label} → 判 {got}（conf {conf:.2f}）")


if __name__ == "__main__":
    main()
