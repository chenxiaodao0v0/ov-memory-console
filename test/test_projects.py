"""项目空间（v2 模型）单元测试。

只测纯函数：ID 校验、项目卡读写往返、ACL 条目生成、落点 URI 拼接。
不碰 OpenViking —— 目录操作由 scripts/verify_projects_loop.py 真机验证。

跑法：python -m unittest discover -s test -p "test_projects.py"
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.projects import (
    slug_for_memory,                  # noqa: E402
    MAX_CUSTOMERS, MAX_PRODUCTS, PROJECTS_ROOT, Project, build_card,
    card_to_project, compile_project, inbox_summary, inbox_uri, parse_card,
    product_uri, project_uri, validate_project,
)


def record(**overrides):
    base = {
        "project_id": "anta-peilian-01",
        "name": "安踏AI陪练一期上线",
        "status": "active",
        "goal": "12月前完成陪练功能上线，覆盖销售话术训练场景",
        "started_at": "2026-11-01",
        "customers": ["安踏"],
        "products": ["AI陪练"],
        "members": [{"user": "alice", "level": "write"}, {"user": "bob", "level": "read"}],
        "admin": "alice",
    }
    base.update(overrides)
    return base


class ValidateTests(unittest.TestCase):
    def test_valid_record_passes(self):
        self.assertEqual(validate_project(record()), [])

    def test_project_id_must_be_ascii_slug(self):
        """项目 ID 是目录名，中文和大写都不该放过。"""
        for bad in ("安踏陪练", "Anta-Peilian", "a", "-abc", "abc-", "a b", ""):
            self.assertTrue(validate_project(record(project_id=bad)),
                            f"{bad!r} 应被拒绝")

    def test_project_id_length_bound(self):
        self.assertEqual(validate_project(record(project_id="ab")), [])
        self.assertEqual(validate_project(record(project_id="a" * 40)), [])
        self.assertTrue(validate_project(record(project_id="a" * 41)))

    def test_name_required(self):
        self.assertTrue(validate_project(record(name="  ")))

    def test_admin_required(self):
        """管理员是 manage 兜底：没有它，成员全离职后目录就锁死了。"""
        self.assertTrue(validate_project(record(admin="")))

    def test_customer_limit(self):
        ok = record(customers=[f"客户{i}" for i in range(MAX_CUSTOMERS)])
        self.assertEqual(validate_project(ok), [])
        over = record(customers=[f"客户{i}" for i in range(MAX_CUSTOMERS + 1)])
        self.assertTrue(any("客户标签最多" in e for e in validate_project(over)))

    def test_product_limit(self):
        ok = record(products=[f"产品{i}" for i in range(MAX_PRODUCTS)])
        self.assertEqual(validate_project(ok), [])
        over = record(products=[f"产品{i}" for i in range(MAX_PRODUCTS + 1)])
        self.assertTrue(any("产品标签最多" in e for e in validate_project(over)))

    def test_member_level_validated(self):
        bad = record(members=[{"user": "alice", "level": "owner"}])
        self.assertTrue(any("read/write/manage" in e for e in validate_project(bad)))

    def test_status_enum(self):
        self.assertTrue(validate_project(record(status="running")))

    def test_done_requires_end_date(self):
        self.assertTrue(any("结束时间" in e for e in validate_project(record(status="done"))))
        self.assertEqual(validate_project(record(status="done", ended_at="2026-12-20")), [])

    def test_end_before_start_rejected(self):
        bad = record(started_at="2026-11-01", ended_at="2026-10-01", status="done")
        self.assertTrue(any("不能早于" in e for e in validate_project(bad)))

    def test_date_format(self):
        self.assertTrue(any("YYYY-MM-DD" in e
                            for e in validate_project(record(started_at="2026/11/01"))))


class AclEntriesTests(unittest.TestCase):
    def test_admin_gets_manage_backstop(self):
        project = compile_project(record(admin="alice", members=[{"user": "bob", "level": "read"}],))
        entries = {e["principal"]: e["level"] for e in project.acl_entries()}
        self.assertEqual(entries["user:alice"], "manage")
        self.assertEqual(entries["user:bob"], "read")

    def test_admin_level_not_downgraded_by_member_entry(self):
        """alice 既在 members 里是 write 又是 admin，必须取 manage。"""
        project = compile_project(record(
            admin="alice", members=[{"user": "alice", "level": "write"}]))
        entries = {e["principal"]: e["level"] for e in project.acl_entries()}
        self.assertEqual(entries["user:alice"], "manage")

    def test_entries_sorted_for_idempotence(self):
        """顺序不定会让「没变化」被误判成「变了」，白触发 95 秒重建。"""
        project = compile_project(record(
            members=[{"user": "zed", "level": "read"}, {"user": "amy", "level": "write"}]))
        principals = [e["principal"] for e in project.acl_entries()]
        self.assertEqual(principals, sorted(principals))


class CardRoundTripTests(unittest.TestCase):
    def test_card_round_trip(self):
        """项目卡写出去再读回来，字段不能丢也不能串。"""
        project = compile_project(record(goal="多行\n目标描述"))
        parsed = card_to_project(parse_card(build_card(project)))
        self.assertEqual(parsed.project_id, project.project_id)
        self.assertEqual(parsed.name, project.name)
        self.assertEqual(parsed.status, project.status)
        self.assertEqual(parsed.customers, project.customers)
        self.assertEqual(parsed.products, project.products)
        self.assertEqual(parsed.members, project.members)
        self.assertEqual(parsed.admin, project.admin)
        self.assertEqual(parsed.started_at, project.started_at)

    def test_goal_newline_flattened(self):
        """frontmatter 值带换行会让后续字段解析错行。"""
        project = compile_project(record(goal="第一行\n第二行"))
        card = build_card(project)
        for line in card.split("---")[1].splitlines():
            if line.startswith("goal:"):
                self.assertNotIn("\n", line)
        self.assertIn("第一行 第二行", card)

    def test_empty_optional_fields(self):
        project = compile_project(record(customers=[], products=[],
                                         started_at="", members=[]))
        parsed = card_to_project(parse_card(build_card(project)))
        self.assertEqual(parsed.customers, ())
        self.assertEqual(parsed.products, ())
        self.assertEqual(parsed.members, ())

    def test_parse_card_without_frontmatter(self):
        self.assertEqual(parse_card("# 只是普通 markdown"), {})
        self.assertEqual(parse_card(""), {})

    def test_multi_customer_and_product_tags(self):
        """一条记忆可以同时涉及多个客户——标签是多值的。"""
        project = compile_project(record(customers=["安踏", "福耀"],
                                         products=["AI陪练", "库存同步"]))
        parsed = card_to_project(parse_card(build_card(project)))
        self.assertEqual(parsed.customers, ("安踏", "福耀"))
        self.assertEqual(parsed.products, ("AI陪练", "库存同步"))


class MembersParsingTests(unittest.TestCase):
    def test_members_accept_multiple_shapes(self):
        """配置来自界面/JSON/老文件，三种写法都得认。"""
        for value in (
            [{"user": "alice", "level": "write"}],
            ["alice:write"],
            {"alice": "write"},
        ):
            project = compile_project(record(members=value))
            self.assertEqual(project.members, (("alice", "write"),), f"输入 {value}")

    def test_member_without_level_defaults_read(self):
        project = compile_project(record(members=["bob"]))
        self.assertEqual(project.members, (("bob", "read"),))


class UriTests(unittest.TestCase):
    def test_project_uri(self):
        self.assertEqual(project_uri("anta-peilian-01"),
                         f"{PROJECTS_ROOT}/anta-peilian-01")
        self.assertEqual(project_uri("anta-peilian-01", "memory"),
                         f"{PROJECTS_ROOT}/anta-peilian-01/memory")

    def test_inbox_uri(self):
        self.assertEqual(inbox_uri(), f"{PROJECTS_ROOT}/_inbox")
        self.assertEqual(inbox_uri("安踏"), f"{PROJECTS_ROOT}/_inbox/安踏")

    def test_product_uri_gives_product_knowledge_a_home(self):
        """没有客户标签的产品通用知识必须有地方去，否则只能丢弃或硬塞。"""
        self.assertEqual(product_uri("AI陪练"),
                         "viking://resources/products/AI陪练")
        self.assertEqual(product_uri("AI陪练", "memory"),
                         "viking://resources/products/AI陪练/memory")

    def test_no_double_slash(self):
        self.assertNotIn("//", project_uri("p", "memory").replace("viking://", ""))


class InboxTests(unittest.TestCase):
    def test_empty_inbox_shape(self):
        """空收件箱也要返回完整结构，前端不用判空分支。"""
        class FakeClient:
            def list_tree(self, key, uri):
                from src.core.ovclient import OVError
                raise OVError(404, "not found")

        summary = inbox_summary(FakeClient(), "k")
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["by_customer"], {})
        self.assertEqual(summary["oldest_days"], 0)


if __name__ == "__main__":
    unittest.main()

class SlugUniquenessTests(unittest.TestCase):
    """副本文件名必须唯一。

    线上踩过：同一作者有大量同名记忆（标题都叫 Summary），只按
    `<owner>-<标题>` 命名会互相覆盖 —— 批量归入 306 条只落下 164 个文件，
    142 条被静默吃掉且没有任何报错。
    """

    def test_same_owner_same_title_still_unique(self):
        a = slug_for_memory("Zejian_Li", "viking://user/Zejian_Li/memories/cases/a.md", "Summary")
        b = slug_for_memory("Zejian_Li", "viking://user/Zejian_Li/memories/cases/b.md", "Summary")
        self.assertNotEqual(a, b, "同名记忆不能映射到同一个文件名")

    def test_different_owner_same_title_unique(self):
        a = slug_for_memory("alice", "viking://user/alice/memories/cases/x.md", "Summary")
        b = slug_for_memory("bob", "viking://user/bob/memories/cases/x.md", "Summary")
        self.assertNotEqual(a, b)

    def test_same_source_is_stable(self):
        """同一来源重复归入要落到同一个文件名（幂等，不会越写越多）。"""
        first = slug_for_memory("alice", "viking://user/alice/memories/cases/x.md", "标题")
        second = slug_for_memory("alice", "viking://user/alice/memories/cases/x.md", "标题")
        self.assertEqual(first, second)

    def test_keeps_title_readable(self):
        name = slug_for_memory("alice", "viking://user/alice/memories/cases/x.md", "陪练系统")
        self.assertIn("alice", name)
        self.assertIn("陪练系统", name)
        self.assertTrue(name.endswith(".md"))
