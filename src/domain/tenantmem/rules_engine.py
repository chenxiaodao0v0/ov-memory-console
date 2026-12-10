"""租户记忆 · 规则引擎（纯函数，无 IO）

**一条规则 = 一个项目空间。** 规则负责三件事：
    1. 从候选池里挑出哪些记忆属于它（match）
    2. 这些记忆写到哪些租户目录（tenants，多租户时扇出多份）
    3. 目录对谁开（members / admin）—— 由 spaces.py 执行，这里只做配置校验

**为什么规则必须独占目录**：ACL 是目录属性，而 `set_acl` 的语义是
「entries 整体替换 direct grants」。同一个目录若被两条规则写，
后跑的会把先跑的成员表静默覆盖掉（实测确认替换语义），
这种 bug 只在「某人某天发现看不了」时才暴露。让规则独占目录，问题从根上不存在。

**为什么匹配不用 LLM**：规则要能解释、能预览、能在 1000 条上跑进 10 秒。
LLM 只放在「提炼」那一步（distill_projects.py），不参与判定。

**候选池的一期结论（别再猜）**：公司环境 events 占 39%，所以池子必须含 events；
需求单号覆盖率仅 2%、表名 2%、类名 10%，这些只能加分不能当必要条件。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

# 成员级别：manage ⊃ write ⊃ read。不能 open（那等于没配权限）。
VALID_LEVELS = ("read", "write", "manage")
# 规则 id 要能安全当文件名/目录名用
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
# 产物子路径：只允许相对的安全段，禁止 .. 和绝对路径
_OUTPUT_BAD = re.compile(r"(^/|\.\.|\\|:)")


@dataclass(frozen=True)
class Condition:
    """一组 AND 条件；列表类字段内部是 OR。

    空列表 = 该字段不限制，不要理解成「必须为空」。
    """

    categories: tuple[str, ...] = ()
    title_contains: tuple[str, ...] = ()
    summary_contains: tuple[str, ...] = ()
    text_contains: tuple[str, ...] = ()
    # 只查文件名（slug）。标题是从正文抽的，文件名是写入时定的，
    # 两者会不一致——「文件名里有」和「标题里有」要能分开配。
    filename_contains: tuple[str, ...] = ()
    # 这条记忆链接到了哪些类别（cases/experiences/...）。
    # 实测链接路径自带类别，所以不用读目标文件。
    links_to_category: tuple[str, ...] = ()
    date_after: str = ""
    date_before: str = ""
    chars_lt: int = 0
    chars_gt: int = 0


@dataclass(frozen=True)
class Rule:
    """编译后的一条规则。"""

    id: str
    name: str
    enabled: bool
    match: Condition
    any_of: tuple[Condition, ...]
    none_of: Condition | None
    tenants: tuple[str, ...]
    members: tuple[tuple[str, str], ...]      # (user_id, level)，按 userId 排序保证幂等
    admin: str
    summary_only: bool
    output: str
    scope_users: tuple[str, ...]              # 空 = 全员
    since_days: int
    limit: int

    def acl_entries(self) -> list[dict[str, str]]:
        """转成 `/api/v1/acl` 的 entries。

        admin 单独是 manage 兜底：成员全离职时目录不能锁死。
        同一 principal 只保留一条（取最高级）——实测同一 principal 出现两条时
        界面会显示成「自定义」，而且实际生效取最高级，容易误读。
        """
        best: dict[str, str] = {}
        order = {"read": 0, "write": 1, "manage": 2}
        for user_id, level in self.members:
            if level not in VALID_LEVELS:
                continue
            if user_id not in best or order[level] > order[best[user_id]]:
                best[user_id] = level
        if self.admin:
            if self.admin not in best or order["manage"] > order[best[self.admin]]:
                best[self.admin] = "manage"
        return [{"principal": f"user:{uid}", "level": lv}
                for uid, lv in sorted(best.items())]


def _as_list(value: Any) -> tuple[str, ...]:
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        return (value.strip(),) if value.strip() else ()
    if not isinstance(value, Iterable):
        return ()
    out = []
    for item in value:
        text = str(item).strip()
        if text:
            out.append(text)
    return tuple(out)


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _compile_condition(raw: dict[str, Any] | None) -> Condition:
    data = raw or {}
    return Condition(
        categories=_as_list(data.get("categories")),
        title_contains=_as_list(data.get("title_contains")),
        summary_contains=_as_list(data.get("summary_contains")),
        text_contains=_as_list(data.get("text_contains")),
        filename_contains=_as_list(data.get("filename_contains")),
        links_to_category=_as_list(data.get("links_to_category")),
        date_after=str(data.get("date_after") or "").strip(),
        date_before=str(data.get("date_before") or "").strip(),
        chars_lt=_as_int(data.get("chars_lt")),
        chars_gt=_as_int(data.get("chars_gt")),
    )


def _hit_alias(haystack: str, needles: tuple[str, ...]) -> bool:
    """任一 needle 命中 haystack。英文按词边界，中文直接子串。

    为什么英文要词边界：`lego` 会把 `college` 搜出来，`anta` 会把 `santa` 搜出来。
    与 rules.py 的 match_alias 保持一致，避免两套判定给出不同答案。
    """
    if not haystack:
        return False
    lowered = haystack.lower()
    for needle in needles:
        if needle.isascii():
            pattern = rf"(?<![a-z0-9]){re.escape(needle.lower())}(?![a-z0-9])"
            if re.search(pattern, lowered):
                return True
        elif needle in haystack:
            return True
    return False


def condition_hit(cond: Condition, memory: dict[str, Any]) -> bool:
    """一条记忆是否满足这组条件。

    `text_contains` 查 title+summary+正文三处：配置里写「陪练」这种泛词时，
    用户期望它出现在哪都能命中，不必记住该填 title_ 还是 summary_。
    """
    if cond.categories:
        category = str(memory.get("category") or "").lower()
        if category not in {c.lower() for c in cond.categories}:
            return False

    title = str(memory.get("title") or "")
    summary = str(memory.get("summary") or "")
    body = str(memory.get("text") or "")

    if cond.title_contains and not _hit_alias(title, cond.title_contains):
        return False
    if cond.summary_contains and not _hit_alias(summary, cond.summary_contains):
        return False
    if cond.text_contains and not _hit_alias(f"{title}\n{summary}\n{body}",
                                             cond.text_contains):
        return False
    if cond.filename_contains:
        stem = str(memory.get("uri") or "").rsplit("/", 1)[-1]
        if stem.endswith(".md"):
            stem = stem[:-3]
        if not _hit_alias(stem, cond.filename_contains):
            return False
    if cond.links_to_category:
        linked = {str(c).lower() for c in (memory.get("link_categories") or ())}
        if not linked & {c.lower() for c in cond.links_to_category}:
            return False

    # 日期缺失时跳过范围条件：日期有三级兜底（路径/正文/空），
    # 缺失是少数，宁可放过也不要因为一条缺日期就整条漏掉。
    date = str(memory.get("date") or "")
    if date:
        if cond.date_after and date < cond.date_after:
            return False
        if cond.date_before and date > cond.date_before:
            return False

    chars = _as_int(memory.get("chars"))
    if cond.chars_lt and chars >= cond.chars_lt:
        return False
    if cond.chars_gt and chars <= cond.chars_gt:
        return False
    return True


def rule_hit(rule: Rule, memory: dict[str, Any]) -> bool:
    """完整规则判定：顶层条件 AND any_of 有一条 AND none_of 全不命中。"""
    if not condition_hit(rule.match, memory):
        return False
    if rule.any_of and not any(condition_hit(c, memory) for c in rule.any_of):
        return False
    if rule.none_of and condition_hit(rule.none_of, memory):
        return False
    return True


def match_rules(rules: Iterable[Rule], memory: dict[str, Any]) -> list[Rule]:
    """一条记忆能进哪些规则。多条是正常的——这正是「多写」的来源。"""
    return [rule for rule in rules if rule.enabled and rule_hit(rule, memory)]


def compile_rule(raw: dict[str, Any]) -> Rule:
    """把一条配置编译成 Rule。缺字段一律给安全默认值，不抛异常。

    容错的理由：规则模板是给管理员手填的，填错某个字段应该让「这条规则不生效」
    而不是「整个控制台起不来」。致命错误由 validate_rule 单独报给界面。
    """
    # any_of / none_of 允许写在 match 内部（表单更自然）或规则顶层（旧写法），两处都认。
    # 统一写在 match 里更好读：所有「怎么判定」的东西都在同一个对象下。
    match_raw = raw.get("match") if isinstance(raw.get("match"), dict) else {}
    any_of_raw = match_raw.get("any_of") or raw.get("any_of") or []
    any_of = tuple(_compile_condition(item) for item in any_of_raw
                   if isinstance(item, dict))
    none_of_raw = match_raw.get("none_of") or raw.get("none_of")
    none_of = _compile_condition(none_of_raw) if isinstance(none_of_raw, dict) else None

    members_raw = raw.get("members") or {}
    if isinstance(members_raw, dict):
        members = tuple(sorted((str(k).strip(), str(v).strip().lower())
                               for k, v in members_raw.items() if str(k).strip()))
    else:
        # 也接受 [{user: xiaoming, level: read}] 这种列表形式，表单提交更自然
        pairs = []
        for item in members_raw:
            if isinstance(item, dict) and str(item.get("user") or "").strip():
                pairs.append((str(item["user"]).strip(),
                              str(item.get("level") or "read").strip().lower()))
        members = tuple(sorted(pairs))

    scope = raw.get("scope") or {}
    if isinstance(scope, str):
        scope = {"users": [] if scope == "all" else [scope]}

    return Rule(
        id=str(raw.get("id") or "").strip(),
        name=str(raw.get("name") or raw.get("id") or "").strip(),
        enabled=bool(raw.get("enabled", True)),
        match=_compile_condition(raw.get("match")),
        any_of=any_of,
        none_of=none_of,
        tenants=_as_list(raw.get("tenants")),
        members=members,
        admin=str(raw.get("admin") or "").strip(),
        summary_only=bool(raw.get("summary_only", True)),
        # 只去空白，不去前导 "/"：绝对路径是配错，要让 validate_rule 报出来，
        # 静默改成相对路径反而会写到一个用户没预期的地方。
        output=str(raw.get("output") or "").strip(),
        scope_users=_as_list(scope.get("users")),
        since_days=_as_int(scope.get("since_days")),
        limit=_as_int(scope.get("limit")) or 300,
    )


def compile_rules(raw: Any) -> list[Rule]:
    """编译整份规则配置（config.json 的 tenant_rules）。"""
    items = raw if isinstance(raw, list) else (raw or {}).get("rules") or []
    return [compile_rule(item) for item in items if isinstance(item, dict)]


def validate_rule(raw: dict[str, Any]) -> list[str]:
    """校验一条规则配置，返回人类可读的错误列表（空 = 通过）。

    只拦「配错了就一定会出事」的项：id 不合法会导致记账串号，
    output 路径不合法会写到目录外，members 级别写错会让 ACL 静默不生效。
    """
    errors: list[str] = []
    rule = compile_rule(raw)

    if not _ID_RE.match(rule.id):
        errors.append(f"规则 id 不合法：{rule.id!r}（小写字母/数字/-/_，2-49 位）")
    if not rule.output:
        errors.append("缺少 output（项目产物子目录，例如 projects/AI陪练）")
    elif _OUTPUT_BAD.search(rule.output):
        errors.append(f"output 含非法字符或越界路径：{rule.output!r}")
    if not rule.tenants:
        errors.append("至少配置一个租户")
    for tenant in rule.tenants:
        if "/" in tenant or ".." in tenant:
            errors.append(f"租户名不能含路径分隔符：{tenant!r}")
    if not rule.members and not rule.admin:
        errors.append("至少要有一个成员或 admin，否则目录只能全员可见或谁都打不开")
    for user_id, level in rule.members:
        if level not in VALID_LEVELS:
            errors.append(f"成员 {user_id} 的级别 {level!r} 无效（只能 read/write/manage）")
    if rule.summary_only is False and not rule.members:
        errors.append("summary_only=false 时必须配成员，否则全文明文无人可管")

    has_condition = (rule.match != Condition() or rule.any_of)
    if not has_condition:
        errors.append("match 为空：这条规则会命中池子里所有记忆")
    return errors


def rule_space_uri(render: Any, tenant: str, rule: Rule) -> str:
    """规则在某个租户下的产物目录 URI。

    render 是注入的 URI 拼接函数（通常 collector.tenant_uri），
    这样本模块保持纯函数、可离线单测，不依赖 OVClient。
    """
    return render(tenant, rule.output)
