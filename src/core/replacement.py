"""按内容推断「被删记忆并入了谁」，用于修复删除造成的断链。

背景：compile 是把 A 的内容并进已有文档 B、再删掉 A。官方 `delete(replacement=B)`
理论上能迁移链接，但它只迁移 `MEMORY_FIELDS` 里的结构字段；cases 正文里的
markdown 链接（`- [A](../experiences/A.md)`）不在迁移范围内，实测照样断。

所以这里换一条路：**用内容重合度反推 A 去了哪**。
前提是提炼前留了快照（snapshot.py），否则拿不到 A 的正文。

判据不是标题相似，而是**被删文档的句子有多少出现在候选文档里**——
内容真的搬过去了才判得出来，猜错的风险比标题匹配低得多。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.core.linkfix import repair as repair_links
from src.core.ovclient import OVClient, OVError, audit
from src.core.snapshot import cleanup as cleanup_snapshot

# 句子最短长度：太短的片段（如「- 完成」）到处都是，会把无关文档误判成候选
MIN_SENTENCE = 12
# 判定阈值：被删文档至少这么多比例的句子能在候选里找到，才认为内容确实并入了它
CONTAIN_RATIO = 0.55


def _sentences(text: str) -> set[str]:
    """把正文切成用于比对的句子集合，剥掉 front-matter 与结构化字段块。"""
    body = re.sub(r"<!-- MEMORY_FIELDS.*?-->", "", text, flags=re.S)
    body = re.sub(r"\A---\n.*?\n---\n", "", body, flags=re.S)
    parts: set[str] = set()
    for raw in re.split(r"[\n。；;！!？?]", body):
        line = raw.strip().lstrip("-*+> ").strip()
        # 去掉 markdown 链接的地址部分，只留文字，避免 URL 干扰
        line = re.sub(r"\]\([^)]*\)", "]", line)
        if len(line) >= MIN_SENTENCE:
            parts.add(line)
    return parts


def _load_snapshot_text(snapshot_dir: Path, name: str) -> str | None:
    try:
        return (snapshot_dir / name).read_text(encoding="utf-8")
    except OSError:
        return None


def infer_replacements(client: OVClient, user: str, snapshot_dir: str | None,
                       deleted_uris: list[str],
                       candidate_uris: list[str]) -> dict[str, Any]:
    """推断每篇被删记忆并入了哪篇存活记忆。

    返回 {"mapping": {被删文件名: 目标文件名}, "details": [...], "lost": [...]}
    - mapping 可直接喂给 linkfix.repair()
    - lost 是找不到归宿的（内容真的丢了），需要告警而不是静默断链
    """
    result: dict[str, Any] = {"mapping": {}, "details": [], "lost": []}
    if not snapshot_dir or not deleted_uris:
        return result
    base = Path(snapshot_dir)
    index_file = base / "_index.json"
    if not index_file.exists():
        return result
    try:
        index = json.loads(index_file.read_text(encoding="utf-8"))
    except Exception:
        return result
    files = index.get("files") or {}

    key = client.user_key(user)
    # 候选文档正文只读一次，多篇被删文件复用
    cands: list[tuple[str, set[str]]] = []
    for uri in candidate_uris:
        try:
            text = client.read_uri(key, uri, raw=True)
        except OVError:
            continue
        cands.append((uri.split("/")[-1], _sentences(text)))

    for dead_uri in deleted_uris:
        dead_name = dead_uri.split("/")[-1]
        local = files.get(dead_uri)
        text = _load_snapshot_text(base, local) if local else None
        if text is None:
            result["lost"].append({"uri": dead_uri, "reason": "快照里没有该文件"})
            continue
        mine = _sentences(text)
        if not mine:
            result["lost"].append({"uri": dead_uri, "reason": "正文过短，无法比对"})
            continue
        scored = []
        for name, theirs in cands:
            hit = len(mine & theirs)
            scored.append((hit / len(mine), name, hit, len(mine)))
        scored.sort(reverse=True)
        best = scored[0] if scored else (0.0, "", 0, len(mine))
        if best[0] >= CONTAIN_RATIO:
            result["mapping"][dead_name] = best[1]
            result["details"].append({
                "deleted": dead_name, "target": best[1],
                "ratio": round(best[0], 3), "matched": best[2], "total": best[3],
            })
        else:
            # 没有任何候选能容纳它，说明内容可能真丢了——不能当合并处理
            result["lost"].append({
                "uri": dead_uri,
                "reason": f"最高重合度仅 {best[0]:.0%}（{best[1]}），未达阈值",
            })
    return result


def handle_deletions(client: OVClient, user: str, run: Any,
                      result: dict[str, Any]) -> None:
    """处理本轮删除：推断内容去向 → 修链；无删除则清掉快照。

    删掉的记忆没有替代关系时，引用它的 cases 会留下死链。这里用「内容重合度」
    反推被删内容并入了哪篇存活文档，再交给 linkfix 改链。
    推断不出来的（内容真的没了）单独告警，不静默跳过。
    """
    deleted = [str(u) for u in (result.get("deletes") or [])]
    snapshot_dir = getattr(run, "snapshot_dir", None)
    if not deleted:
        cleanup_snapshot(snapshot_dir)
        return

    touched = [str(u) for u in (result.get("updates") or [])]
    touched += [str(u) for u in (result.get("adds") or [])]
    try:
        inferred = infer_replacements(client, user, snapshot_dir, deleted, touched)
    except Exception as exc:
        audit(client.config.audit_log,
              {"action": "distill_infer_failed", "user": user, "run_id": run.run_id,
               "error": str(exc)[:200]})
        return

    mapping = inferred.get("mapping") or {}
    if mapping:
        try:
            repair_links(client, user, mapping, dry_run=False)
        except Exception as exc:
            audit(client.config.audit_log,
                  {"action": "distill_repair_failed", "user": user,
                   "run_id": run.run_id, "error": str(exc)[:200]})
    audit(client.config.audit_log,
          {"action": "distill_replacement", "user": user, "run_id": run.run_id,
           "deleted": len(deleted), "inferred": len(mapping),
           "lost": len(inferred.get("lost") or []),
           "mapping": mapping,
           "lost_detail": inferred.get("lost") or []})
