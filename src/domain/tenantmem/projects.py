"""项目空间 · v2 模型

**核心模型（详见 docs/DESIGN-project-memory-v2.md）**：
    项目 = 一次有始有终的交付（同一目标 + 同一批人 + 时间连续）
    客户 / 产品 = 标签，不再决定记忆放在哪

落点：
    projects/<project_id>/_project.md       项目卡（元数据）
    projects/<project_id>/memory/           归集来的记忆副本
    projects/<project_id>/cards/            提炼产物
    projects/_inbox/<客户>/                  客户明确但项目未定
    products/<产品>/memory/                  产品通用知识（不属于任何项目）

**为什么项目 ID 用纯英文且不可改**：ACL 打在目录上，改名要迁目录 + 重配权限。
名称只是展示，改多少次都不影响目录。

**为什么一条记忆只落一处**：项目是互斥的（一次交付一个目标），
所以不会出现「对比安踏和福耀」要写两份副本的一致性问题。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from src.core.ovclient import OVClient, OVError
from src.domain.tenantmem.collector import _write_with_retry
from src.domain.tenantmem.spaces import (
    AclOutcome, apply_rule_acl, ensure_space_dir, require_acl_enabled,
)

PROJECTS_ROOT = "viking://resources/projects"
PRODUCTS_ROOT = "viking://resources/products"
INBOX_NAME = "_inbox"
PROJECT_FILE = "_project.md"
# 里程碑段：由提炼任务填充，编辑项目时**必须原样保留**（build_card 整篇重建）
MILESTONE_HEADING = "## 关键里程碑"
MILESTONE_PLACEHOLDER = "（由提炼任务填充）"
MEMORY_SUBDIR = "memory"
# 项目记忆列表分页：一页读多少条（读文件是逐个请求，多了明显变慢）
MEMORY_PAGE_SIZE = 20
MEMORY_PAGE_SIZE_MAX = 100
# 读记忆副本时并发几路（每个文件一次 HTTP GET）
MEMORY_READ_WORKERS = 8

# 纯英文 ID：2-40 位小写字母/数字/连字符，**首尾必须是字母或数字**。
# 首尾允许连字符会建出 `abc-` 这种看着像被截断的目录名，先禁掉。
PROJECT_ID_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])$")

STATUSES = ("active", "done", "archived")
MAX_CUSTOMERS = 3
MAX_PRODUCTS = 2

# 新建目录的 ACL 重试：索引是异步建的，no context record 会在几秒内自愈
_ACL_ATTEMPTS = 3
_ACL_RETRY_SECONDS = 4.0

# 项目卡 frontmatter 里用逗号分隔的列表字段
_LIST_FIELDS = ("customers", "products", "members")


@dataclass
class Project:
    """一个项目。字段与 _project.md 的 frontmatter 一一对应。"""

    project_id: str
    name: str
    status: str = "active"
    goal: str = ""
    started_at: str = ""
    ended_at: str = ""
    customers: tuple[str, ...] = ()
    products: tuple[str, ...] = ()
    members: tuple[tuple[str, str], ...] = ()   # (user, level)
    admin: str = ""
    # 里程碑提炼的水位：界面上判断「距上次提炼新增了多少条记忆」
    milestones_updated_at: str = ""
    milestones_source_count: int = 0

    def acl_entries(self) -> list[dict[str, str]]:
        """成员表转 ACL 条目；管理员兜底 manage，防成员全离职后目录锁死。"""
        best: dict[str, str] = {}
        for user, level in self.members:
            user = str(user or "").strip()
            if user:
                best[user] = str(level or "read").strip().lower()
        if self.admin:
            best[self.admin] = "manage"
        return [{"principal": f"user:{u}", "level": lv} for u, lv in sorted(best.items())]

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id, "name": self.name, "status": self.status,
            "goal": self.goal, "started_at": self.started_at, "ended_at": self.ended_at,
            "customers": list(self.customers), "products": list(self.products),
            "members": [{"user": u, "level": lv} for u, lv in self.members],
            "admin": self.admin,
            "milestones_updated_at": self.milestones_updated_at,
            "milestones_source_count": self.milestones_source_count,
        }


def project_uri(project_id: str, *parts: str) -> str:
    pieces = [PROJECTS_ROOT, project_id, *parts]
    return "/".join(piece.strip("/") for piece in pieces if piece)


def inbox_uri(customer: str = "") -> str:
    pieces = [PROJECTS_ROOT, INBOX_NAME, customer]
    return "/".join(piece.strip("/") for piece in pieces if piece)


def product_uri(product: str, *parts: str) -> str:
    pieces = [PRODUCTS_ROOT, product, *parts]
    return "/".join(piece.strip("/") for piece in pieces if piece)


def slug_for_memory(owner: str, source_uri: str, title: str = "") -> str:
    """项目副本的文件名：`<owner>-<标题>-<源URI短哈希>.md`。

    **短哈希不能省**：记忆标题大量重名（一堆 `Summary`），只按 `<owner>-<标题>`
    命名的话，同一个人的同名记忆在批量归入时会互相覆盖。
    实测 306 条判定只落下 164 个文件 —— 142 条被静默吃掉，且没有任何报错。

    owner 前缀解决「不同人的同名记忆」，哈希解决「同一个人的同名记忆」。
    """
    import hashlib

    from src.domain.tenantmem.collector import slug

    raw = str(source_uri or "")
    name = slug(title) if title else slug(raw.rsplit("/", 1)[-1].removesuffix(".md"))
    owner = str(owner or "").strip() or "unknown"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{owner}-{name}-{digest}.md"


def validate_project(record: dict[str, Any]) -> list[str]:
    """校验一条项目配置。返回错误列表，空表示通过。

    保存前必须校验：项目 ID 是目录名，写错会建出一个无法使用又删不掉的位置。
    """
    errors: list[str] = []
    project_id = str(record.get("project_id") or "").strip()
    if not PROJECT_ID_RE.match(project_id):
        errors.append("项目 ID 必须是 2-40 位小写字母/数字/连字符，且以字母或数字开头")
    if not str(record.get("name") or "").strip():
        errors.append("项目名称不能为空")
    status = str(record.get("status") or "active").strip()
    if status not in STATUSES:
        errors.append(f"status 只能是 {'/'.join(STATUSES)}")

    customers = _as_list(record.get("customers"))
    if len(customers) > MAX_CUSTOMERS:
        errors.append(f"客户标签最多 {MAX_CUSTOMERS} 个（当前 {len(customers)}）")
    products = _as_list(record.get("products"))
    if len(products) > MAX_PRODUCTS:
        errors.append(f"产品标签最多 {MAX_PRODUCTS} 个（当前 {len(products)}）")

    admin = str(record.get("admin") or "").strip()
    if not admin:
        errors.append("必须指定管理员：成员全部离职后，没有 manage 就再也进不去了")

    for user, level in _as_pairs(record.get("members")):
        if not user:
            errors.append("成员名不能为空")
        if level not in ("read", "write", "manage"):
            errors.append(f"成员 {user} 的级别只能是 read/write/manage（当前 {level}）")

    started = str(record.get("started_at") or "").strip()
    ended = str(record.get("ended_at") or "").strip()
    if started and not _is_date(started):
        errors.append("开始时间格式应为 YYYY-MM-DD")
    if ended:
        if not _is_date(ended):
            errors.append("结束时间格式应为 YYYY-MM-DD")
        elif started and _is_date(started) and ended < started:
            errors.append("结束时间不能早于开始时间")
    if status == "done" and not ended:
        errors.append("已结项的项目必须填结束时间")
    return errors


def compile_project(record: dict[str, Any]) -> Project:
    """把配置字典转成 Project。不校验 —— 校验用 validate_project。"""
    return Project(
        project_id=str(record.get("project_id") or "").strip(),
        name=str(record.get("name") or "").strip(),
        status=str(record.get("status") or "active").strip() or "active",
        goal=str(record.get("goal") or "").strip(),
        started_at=str(record.get("started_at") or "").strip(),
        ended_at=str(record.get("ended_at") or "").strip(),
        customers=tuple(_as_list(record.get("customers"))),
        products=tuple(_as_list(record.get("products"))),
        members=tuple(_as_pairs(record.get("members"))),
        admin=str(record.get("admin") or "").strip(),
    )


def extract_section(card: str, heading: str = MILESTONE_HEADING) -> str:
    """从项目卡里取出某一段（含标题行），取不到返回空串。

    用于「编辑项目时保留里程碑」——build_card 是整篇重建，不先捞出来就丢了。
    """
    text = card or ""
    index = text.find(heading)
    if index < 0:
        return ""
    # 兼容旧格式：元数据注释曾放在标题上一行，取段时一并带上，
    # 否则重建会丢掉它 → 内容永远"不一致" → 反复重写撞 409
    line_start = text.rfind("\n", 0, index) + 1
    previous = text.rfind("\n", 0, max(line_start - 1, 0)) + 1
    before = text[previous:line_start].strip()
    if before.startswith("<!-- milestones"):
        index = previous
    tail = text[index + len(heading):]
    stop = tail.find("\n## ")
    body = tail if stop < 0 else tail[:stop]
    return (heading + body).rstrip() + "\n"


def build_card(project: Project, milestones: str = "") -> str:
    """生成 _project.md。

    frontmatter 是机器读的（登录取证、Jev 判据来源），
    正文的「目标」是给人看的 —— 但两者内容一致，避免双份真相。
    """
    lines = [
        "---",
        f"project_id: {project.project_id}",
        f"name: {project.name}",
        f"status: {project.status}",
        f"goal: {_flat(project.goal)}",
        f"started_at: {project.started_at}",
        f"ended_at: {project.ended_at}",
        f"customers: {', '.join(project.customers)}",
        f"products: {', '.join(project.products)}",
        f"members: {', '.join(f'{u}:{lv}' for u, lv in project.members)}",
        f"admin: {project.admin}",
        f"milestones_updated_at: {project.milestones_updated_at}",
        f"milestones_source_count: {project.milestones_source_count}",
        "---",
        "",
        f"# {project.name}",
        "",
        "## 目标",
        project.goal or "（未填）",
        "",
        # 里程碑段：传进来就原样写回，没传就留占位
        (milestones.rstrip() if milestones.strip() else MILESTONE_HEADING + "\n" + MILESTONE_PLACEHOLDER),
        "",
    ]
    return "\n".join(lines)


def parse_card(text: str) -> dict[str, Any]:
    """读回 _project.md。frontmatter 缺失或不完整时返回能读到的部分。"""
    body = text or ""
    if not body.startswith("---"):
        return {}
    end = body.find("\n---", 3)
    if end < 0:
        return {}
    record: dict[str, Any] = {}
    for line in body[3:end].splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key in _LIST_FIELDS:
            record[key] = value
        else:
            record[key] = value
    return record


def card_to_project(record: dict[str, Any]) -> Project:
    """frontmatter → Project。列表字段在卡里是逗号分隔字符串。"""
    def split(name: str) -> list[str]:
        return [piece.strip() for piece in str(record.get(name) or "").split(",") if piece.strip()]

    members: list[tuple[str, str]] = []
    for piece in split("members"):
        user, _, level = piece.partition(":")
        if user.strip():
            members.append((user.strip(), (level.strip() or "read").lower()))

    return Project(
        project_id=str(record.get("project_id") or "").strip(),
        name=str(record.get("name") or "").strip(),
        status=str(record.get("status") or "active").strip() or "active",
        goal=str(record.get("goal") or "").strip(),
        started_at=str(record.get("started_at") or "").strip(),
        ended_at=str(record.get("ended_at") or "").strip(),
        customers=tuple(split("customers")),
        products=tuple(split("products")),
        members=tuple(members),
        admin=str(record.get("admin") or "").strip(),
        milestones_updated_at=str(record.get("milestones_updated_at") or "").strip(),
        milestones_source_count=int(str(record.get("milestones_source_count") or "0").strip() or 0),
    )


def save_project(client: OVClient, key: str, project: Project,
                 report: list[AclOutcome] | None = None) -> AclOutcome | None:
    """建目录 → 收紧 ACL → 写项目卡。

    **顺序不能反**：先写卡再设 ACL，会在两次操作之间留一个「目录全员可读」的
    窗口；而且刚写完文件时 set_acl 会撞 409（服务端还在建索引）。
    实测过：写完 20 个文件再 set_acl 失败，目录留在 inherit，局外人能直接读。

    ACL 复用 `spaces.apply_rule_acl`：它已处理「目录刚建、索引未就绪」
    （no context record）的重试，这里没必要再实现一遍。
    """
    uri = project_uri(project.project_id)
    require_acl_enabled(client)
    client.mkdir(key, uri)                     # 目录必须先存在

    # 目录刚建时索引是异步建的，get_acl 会短暂报 "no context record"。
    # spaces.apply_rule_acl 内部已重试一次，实测连建多个项目时仍会漏一次，
    # 所以这里再加一层有界重试：宁可多等几秒，也不要留下一个没锁的空目录。
    outcome = None
    for attempt in range(_ACL_ATTEMPTS):
        outcome = apply_rule_acl(client, key, uri, project)
        if not outcome.error:
            break
        if "no context record" not in outcome.error or attempt >= _ACL_ATTEMPTS - 1:
            break
        time.sleep(_ACL_RETRY_SECONDS * (attempt + 1))
        ensure_space_dir(client, key, uri)

    if report is not None:
        report.append(outcome)

    # ACL 没锁上就不写内容：门没锁上就不搬东西
    if outcome.error:
        return outcome

    client.mkdir(key, project_uri(project.project_id, MEMORY_SUBDIR))
    _write_card_if_changed(client, key, project)
    return outcome


def _write_card_if_changed(client: OVClient, key: str, project: Project) -> None:
    """内容没变就不写。

    OV 的写入是异步索引的，紧接着重复写同一路径会 409「resource is busy」。
    实测连存两次同一份配置就会撞上。先比对内容既能避开写锁，
    也省掉一次无意义的索引重建。
    """
    uri = project_uri(project.project_id, PROJECT_FILE)
    existing = ""
    try:
        existing = client.read_uri(key, uri)
    except OVError:
        existing = ""                           # 读不到说明还没写过，照写
    # 里程碑的元数据也是提炼产物，编辑表单里没有这两项 —— 传空就沿用卡里已有的，
    # 否则「点完提炼再改项目名」会把 updated_at 抹掉，界面上的「新增 N 条」提示就废了
    if existing and not project.milestones_updated_at:
        record = parse_card(existing)
        project.milestones_updated_at = str(record.get("milestones_updated_at") or "").strip()
        project.milestones_source_count = int(
            str(record.get("milestones_source_count") or "0").strip() or 0)
    # 里程碑是提炼产物，不归编辑表单管 —— 重建卡片时必须原样带回去
    card = build_card(project, extract_section(existing))
    if existing == card:
        return
    _write_with_retry(client, key, uri, card)


def load_project(client: OVClient, key: str, project_id: str) -> Project | None:
    """读一个项目；不存在返回 None。"""
    try:
        text = client.read_uri(key, project_uri(project_id, PROJECT_FILE))
    except OVError as exc:
        if exc.status in (404, 400):
            return None
        raise
    record = parse_card(text)
    if not record:
        return None
    project = card_to_project(record)
    if not project.project_id:
        project.project_id = project_id
    return project


def list_projects(client: OVClient, key: str) -> list[dict[str, Any]]:
    """列出所有项目。

    只认 `_project.md` 存在的目录 —— 有目录没卡片的（比如建了一半失败的）
    不算项目，列出来只会让人困惑。
    """
    try:
        nodes = client.list_tree(key, PROJECTS_ROOT)
    except OVError as exc:
        if exc.status == 404:
            return []
        raise

    ids: list[str] = []
    for node in nodes:
        if not isinstance(node, dict) or not node.get("isDir"):
            continue
        name = str(node.get("rel_path") or node.get("name") or "").strip("/")
        if not name or "/" in name or name == INBOX_NAME:
            continue
        ids.append(name)

    out: list[dict[str, Any]] = []
    for project_id in ids:
        project = load_project(client, key, project_id)
        if project is None:
            continue
        item = project.to_dict()
        item["memory_count"] = _count_memories(client, key, project_id)
        out.append(item)
    out.sort(key=lambda item: (item.get("status") != "active", item.get("started_at") or ""),
             reverse=False)
    return out


def inbox_memories(client: OVClient, key: str, customer: str) -> list[dict[str, Any]]:
    """列出某个客户收件箱里的记忆副本（`_inbox/<客户>/*.md`）。

    收件箱是「客户明确、项目未定」的暂存区，光有计数没法处理 ——
    得能看到里面到底是哪几条，才能判断该建什么项目、或者直接丢弃。
    """
    from src.domain.tenantmem.collector import parse_header, sanitize_title, strip_header
    from src.domain.tenantmem.features import build_feature

    base = inbox_uri(customer)
    try:
        nodes = client.list_tree(key, base)
    except OVError as exc:
        if exc.status == 404:
            return []
        raise

    out: list[dict[str, Any]] = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("isDir"):
            continue
        uri = str(node.get("uri") or "")
        name = uri.rsplit("/", 1)[-1]
        if not name.endswith(".md") or name.startswith("."):
            continue
        try:
            raw = client.read_uri(key, uri)
        except OVError:
            continue
        meta = parse_header(raw)
        feature = build_feature({"uri": uri, "category": meta.get("category", "")},
                                strip_header(raw))
        out.append({
            "uri": uri,
            "title": sanitize_title(str(meta.get("zh_title") or "") or feature.title),
            "category": meta.get("category", ""),
            "owner": meta.get("owner", ""),
            "source": meta.get("source", ""),
            "collected_at": meta.get("collected_at", ""),
        })
    out.sort(key=lambda item: item.get("collected_at") or "", reverse=True)
    return out


def inbox_summary(client: OVClient, key: str) -> dict[str, Any]:
    """收件箱统计：按客户分组计数 + 最老一条几天了。

    最老天数是清理机制的关键：没有它，_inbox 必然变成没人敢动的垃圾堆。
    """
    base = inbox_uri()
    try:
        nodes = client.list_tree(key, base)
    except OVError as exc:
        if exc.status == 404:
            return {"total": 0, "by_customer": {}, "oldest_days": 0}
        raise

    by_customer: dict[str, int] = {}
    oldest_ts = ""
    for node in nodes:
        if not isinstance(node, dict):
            continue
        name = str(node.get("rel_path") or node.get("name") or "").strip("/")
        if not name or "/" in name:
            continue
        folder = f"{base}/{name}"
        try:
            leaves = client.list_tree(key, folder)
        except OVError:
            continue
        count = 0
        for leaf in leaves:
            if not isinstance(leaf, dict) or leaf.get("isDir"):
                continue
            leaf_name = str(leaf.get("rel_path") or leaf.get("name") or "")
            if not leaf_name.endswith(".md") or "/" in leaf_name:
                continue
            count += 1
            stamp = str(leaf.get("mod_time") or leaf.get("modified_at") or "")
            if stamp and (not oldest_ts or stamp < oldest_ts):
                oldest_ts = stamp
        if count:
            by_customer[name] = count

    return {
        "total": sum(by_customer.values()),
        "by_customer": by_customer,
        "oldest_days": _days_since(oldest_ts),
    }


def delete_project(client: OVClient, key: str, project_id: str) -> None:
    client.delete_path(key, project_uri(project_id), recursive=True)


@dataclass(frozen=True)
class SpaceAcl:
    """为一个非项目空间（收件箱 / 产品空间）生成 ACL 条目。

    这些空间不是某个人建的，所以只给管理员 manage：内容还没归属，
    让普通成员看到反而会混淆「这到底算不算我的项目记忆」。
    等人工把记忆归到项目后，项目目录才有成员权限。
    """

    admin: str

    def acl_entries(self) -> list[dict[str, str]]:
        if not self.admin:
            return []
        return [{"principal": f"user:{self.admin}", "level": "manage"}]


def ensure_owned_space(client: OVClient, key: str, uri: str, admin: str) -> AclOutcome:
    """建目录 + 收紧 ACL（只给管理员）。已存在且已收紧时幂等跳过。"""
    ensure_space_dir(client, key, uri)
    return apply_rule_acl(client, key, uri, SpaceAcl(admin))


# ---------- 内部工具 ----------

def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [piece.strip() for piece in value.split(",") if piece.strip()]
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _as_pairs(value: Any) -> list[tuple[str, str]]:
    """成员既接受 [{"user","level"}] 也接受 ["alice:write"] 和 {"alice": "write"}。"""
    pairs: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for user, level in value.items():
            if str(user).strip():
                pairs.append((str(user).strip(), str(level or "read").strip().lower()))
    elif isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, dict):
                user = str(item.get("user") or "").strip()
                if user:
                    pairs.append((user, str(item.get("level") or "read").strip().lower()))
            elif isinstance(item, str) and item.strip():
                user, _, level = item.partition(":")
                pairs.append((user.strip(), (level.strip() or "read").lower()))
    return sorted(pairs)


def _flat(text: str) -> str:
    """frontmatter 值不能带换行，否则解析会错行。"""
    return " ".join(str(text or "").split())


def _is_date(value: str) -> bool:
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", value))


def _count_memories(client: OVClient, key: str, project_id: str) -> int:
    try:
        nodes = client.list_tree(key, project_uri(project_id, MEMORY_SUBDIR))
    except OVError:
        return 0
    return sum(1 for node in nodes
               if isinstance(node, dict) and not node.get("isDir")
               and str(node.get("rel_path") or node.get("name") or "").endswith(".md"))


def _days_since(stamp: str) -> int:
    """mod_time 可能是 ISO 串也可能是时间戳，取不到就当 0。"""
    from datetime import datetime, timezone

    if not stamp:
        return 0
    try:
        if re.match(r"^\d+(\.\d+)?$", stamp):
            moment = datetime.fromtimestamp(float(stamp), tz=timezone.utc)
        else:
            moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return max(0, (datetime.now(timezone.utc) - moment).days)
    except (ValueError, OSError):
        return 0

def write_card(client: OVClient, key: str, project: Project,
               milestones: str = "") -> None:
    """写项目卡（可带里程碑段）。"""
    uri = project_uri(project.project_id, PROJECT_FILE)
    _write_with_retry(client, key, uri, build_card(project, milestones))
