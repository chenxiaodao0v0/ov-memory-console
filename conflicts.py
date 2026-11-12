"""分享前的冲突检测：发现团队里已有高度相似的内容时，先提示再决定。

背景：记忆反复「读→提炼→分享」会形成回流循环——同一条经验被多人转述后
重新分享，团队目录里长出多份措辞不同的副本，数量被误当成「多方验证」。
这层检测就是为了在写入前拦住这种情况。

判定依据是 OpenViking 自己的语义检索（实测同一内容的改写版 score 0.91-0.98，
同主题不同内容 0.78-0.88，无关内容 <0.6），因此阈值取 0.90：宁可漏拦，不可误拦。

权限事实（决定了能提供哪些选项）：
- 本人目录：user:<id> = manage，可覆盖
- 他人目录：只有 group read，**无法覆盖**，所以只提供「取消 / 标注并存 / 提交裁决」
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ovclient import OVClient, OVError, audit

# 默认相似度阈值。实测校准（2026-11-12）：
#   同一内容的个人原文 vs 团队副本 → 0.898 / 0.910 / 0.912
#   同主题不同内容 → 0.69 左右
# 所以 0.85 能稳定命中同源副本，又不会把同主题误判成重复
DEFAULT_THRESHOLD = 0.85
# 索引自动生成的摘要文件，不是用户内容，查重时跳过
SKIP_NAMES = (".overview.md", ".abstract.md", ".summary.md")
# 取内容开头多少字符作为检索 query。标题+首段最能代表「讲的是哪件事」
QUERY_PREFIX_CHARS = 400
# 送检时最多比对多少条命中（够判断即可，避免长列表）
MAX_CANDIDATES = 5
# 裁决请求的存放目录（相对于项目根）
CONFLICT_DIR = Path("conflicts")


def _strip_fields(text: str) -> str:
    """去掉 MEMORY_FIELDS 与 YAML 头，只留正文。"""
    import re

    body = re.sub(r"<!-- MEMORY_FIELDS.*?-->", "", text, flags=re.S)
    body = re.sub(r"\A---\n.*?\n---\n", "", body, flags=re.S)
    return body.strip()


def _query_of(text: str) -> str:
    """取正文前若干字符作为检索 query（标题与结论通常在最前面）。"""
    body = _strip_fields(text)
    return body[:QUERY_PREFIX_CHARS].replace("\n", " ").strip()


def _owner_of(uri: str) -> str | None:
    """从团队/共享 URI 推断归属成员：.../<team>/<member>/<category>/x.md"""
    parts = [p for p in str(uri).split("/") if p]
    for marker in ("team-memory", "share"):
        if marker in parts:
            index = parts.index(marker)
            rest = parts[index + 1:]
            # team-memory 下多一层团队 slug；share 下直接是成员名
            if marker == "team-memory":
                return rest[1] if len(rest) > 1 else None
            return rest[0] if rest else None
    return None


def check(client: OVClient, user: str, uris: list[str], team_id: str | None,
          threshold: float = DEFAULT_THRESHOLD) -> dict[str, Any]:
    """对要分享的记忆做查重，返回每条的被检结果与冲突列表。"""
    key = client.user_key(user)
    target = None
    if team_id:
        team = client.team_service.store.get(team_id)
        if team is not None:
            target = client.team_service.team_uri(team.slug)
    scope_root = target or client.config.share_root

    reports: list[dict[str, Any]] = []
    for uri in uris:
        try:
            raw = client.read_uri(key, uri, raw=True)
        except OVError as exc:
            reports.append({"uri": uri, "error": exc.message, "conflicts": []})
            continue
        query = _query_of(raw)
        if not query:
            reports.append({"uri": uri, "conflicts": [], "note": "正文为空，跳过查重"})
            continue
        try:
            result = client.search(key, query, target_uri=scope_root,
                                   limit=MAX_CANDIDATES, score_threshold=threshold)
        except OVError as exc:
            reports.append({"uri": uri, "error": f"检索失败：{exc.message}", "conflicts": []})
            continue

        own_name = uri.split("/")[-1]
        conflicts: list[dict[str, Any]] = []
        for hit in result.get("hits") or []:
            hit_uri = str(hit.get("uri") or "")
            if not hit_uri or hit_uri == uri:
                continue
            # 只跳过「完全相同的那一条」，跨空间的同源副本要保留
            # （个人原文 vs 团队副本同名，正是最典型的重复来源）
            if hit_uri == uri:
                continue
            # 索引生成的摘要文件不是用户内容，不该算冲突
            if hit_uri.split("/")[-1] in SKIP_NAMES:
                continue
            owner = _owner_of(hit_uri)
            conflicts.append({
                "uri": hit_uri,
                "name": hit_uri.split("/")[-1],
                "score": round(float(hit.get("score") or 0), 3),
                "owner": owner,
                # 只有自己的内容才可能覆盖
                "mine": bool(owner and owner == user),
                "abstract": (hit.get("abstract") or "").strip()[:240],
            })
        reports.append({"uri": uri, "conflicts": conflicts})

    total = sum(len(r.get("conflicts") or []) for r in reports)
    audit(client.config.audit_log, {"action": "conflict_check", "user": user,
                                    "team_id": team_id, "uris": len(uris),
                                    "threshold": threshold, "found": total})
    return {"user": user, "team_id": team_id, "scope": scope_root,
            "threshold": threshold, "reports": reports, "total": total}


def record(client: OVClient, user: str, uri: str, target_refs: list[str],
           relation: str, note: str = "") -> dict[str, Any]:
    """把「这条分享与哪些内容重叠」记下来，供界面和后续审计查看。

    刻意不写进记忆文件本身：记忆正文由 OpenViking 的 schema 管理，
    强插自定义字段可能被校验拒绝。这里落一份本地台账。
    """
    folder = Path(client.config.audit_log).parent / CONFLICT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in uri.split("/")[-1])[:60]
    record = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "user": user,
        "uri": uri,
        "relation": relation,
        "note": note,
        "targets": target_refs,
    }
    path = folder / f"{stamp}__{safe}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    audit(client.config.audit_log, {"action": "conflict_record", "user": user,
                                    "uri": uri, "relation": relation,
                                    "targets": len(target_refs)})
    return {"ok": True, "record": record, "path": str(path)}


def load_records(client: OVClient, limit: int = 50) -> list[dict[str, Any]]:
    """读最近的冲突标注记录（供界面展示「这条标过重复」）。"""
    folder = Path(client.config.audit_log).parent / CONFLICT_DIR
    if not folder.exists():
        return []
    files = sorted(folder.glob("*.json"), reverse=True)[:limit]
    out: list[dict[str, Any]] = []
    for path in files:
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return out
