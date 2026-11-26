"""租户记忆 · 规则引擎单元测试。

全部离线：不碰 OpenViking、不碰数据库、不调模型。用例用真实业务语料
（安踏、AI陪练、小美、星巴克）而不是 foo/bar，这样匹配逻辑改坏时
失败信息本身就能说明业务影响。

    python -m unittest discover -s test -v
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.rules_engine import (             # noqa: E402
    Condition, compile_rule, compile_rules, condition_hit, match_rules,
    rule_hit, rule_space_uri, validate_rule,
)


def memory(title: str = "", summary: str = "", text: str = "",
           category: str = "cases", date: str = "2026-11-23",
           chars: int = 1200) -> dict:
    return {"uri": "viking://user/alice/memories/cases/x.md", "category": category,
            "title": title, "summary": summary, "text": text,
            "date": date, "chars": chars}


def anta_rule(**overrides) -> dict:
    raw = {
        "id": "anta-project-a",
        "name": "安踏项目A",
        "tenants": ["安踏"],
        "members": {"alice": "write", "bob": "read"},
        "admin": "alice",
        "output": "projects/安踏项目A",
        "match": {"any_of": [{"title_contains": ["安踏", "anta"]},
                             {"text_contains": ["项目A"]}]},
    }
    raw.update(overrides)
    return raw


class CompileTests(unittest.TestCase):
    def test_minimal_rule_gets_safe_defaults(self):
        """只给 id 也能编译出来，不能抛异常——表单只填一半也要能预览。"""
        rule = compile_rule({"id": "x"})
        self.assertTrue(rule.enabled)
        self.assertEqual(rule.members, ())
        self.assertEqual(rule.tenants, ())

    def test_members_accept_dict_and_list(self):
        """两种成员写法都要支持：字典适合配置文件，列表适合表单提交。"""
        by_dict = compile_rule(anta_rule(members={"bob": "read", "alice": "write"}))
        by_list = compile_rule(anta_rule(members=[{"user": "bob", "level": "read"},
                                                  {"user": "alice", "level": "write"}]))
        self.assertEqual(by_dict.members, by_list.members)
        # 排序保证幂等：同样的配置两次编译结果一致，ACL 快照比对才不会误报变更
        self.assertEqual(by_dict.members, (("alice", "write"), ("bob", "read")))

    def test_scope_all_string(self):
        self.assertEqual(compile_rule(anta_rule(scope="all")).scope_users, ())

    def test_compile_rules_skips_non_dict(self):
        rules = compile_rules([anta_rule(), "垃圾", None])
        self.assertEqual([r.id for r in rules], ["anta-project-a"])


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.rule = compile_rule(anta_rule())

    def test_chinese_title_hits(self):
        self.assertTrue(rule_hit(self.rule, memory(title="安踏项目A拜访小美")))

    def test_english_alias_needs_word_boundary(self):
        """`anta` 不能匹配 `Santa`——真实误报样本，与 rules.py 的判定保持一致。"""
        self.assertFalse(rule_hit(self.rule, memory(title="Santa Clara 机房扩容")))
        self.assertTrue(rule_hit(self.rule, memory(title="ANTA 库存同步")))

    def test_text_contains_scans_title_summary_and_body(self):
        """配「项目A」这种泛词时，用户不该记得到底该填 title_ 还是 summary_。"""
        self.assertTrue(rule_hit(self.rule, memory(summary="讨论项目A的上线节奏")))
        self.assertTrue(rule_hit(self.rule, memory(text="今天跟项目A对齐了接口")))
        self.assertFalse(rule_hit(self.rule, memory(title="福耀报价单")))

    def test_categories_filter(self):
        cond = Condition(categories=("cases", "experiences"))
        self.assertTrue(condition_hit(cond, memory(category="cases")))
        self.assertFalse(condition_hit(cond, memory(category="trajectories")))

    def test_none_of_excludes(self):
        """内部工具的记忆不能进客户项目空间——这是配错就会泄漏的一类。"""
        rule = compile_rule(anta_rule(
            none_of={"title_contains": ["内部工具", "测试脚手架"]}))
        self.assertFalse(rule_hit(rule, memory(title="安踏项目A 内部工具脚本")))
        self.assertTrue(rule_hit(rule, memory(title="安踏项目A 拜访小美")))

    def test_date_range(self):
        cond = Condition(date_after="2026-11-01", date_before="2026-12-01")
        self.assertTrue(condition_hit(cond, memory(date="2026-11-23")))
        self.assertFalse(condition_hit(cond, memory(date="2026-10-31")))
        self.assertFalse(condition_hit(cond, memory(date="2026-12-02")))

    def test_missing_date_skips_range_instead_of_dropping(self):
        """日期有三级兜底，缺日期是少数；宁可放过，也别因为一条缺日期整条漏掉。"""
        cond = Condition(date_after="2026-11-01")
        self.assertTrue(condition_hit(cond, memory(date="")))

    def test_filename_contains_only_checks_uri(self):
        """文件名和标题会不一致：文件名是写入时定的，标题是从正文抽的。"""
        cond = Condition(filename_contains=("星巴克",))
        with_file = memory(title="标题里没有")
        with_file["uri"] = "viking://x/星巴克-错题集.md"
        self.assertTrue(condition_hit(cond, with_file))
        only_title = memory(title="星巴克错题集")
        only_title["uri"] = "viking://x/other.md"
        self.assertFalse(condition_hit(cond, only_title))

    def test_links_to_category(self):
        """按「它链接到了哪些类别」筛选——实测链接路径自带类别。"""
        cond = Condition(links_to_category=("experiences",))
        linked = memory()
        linked["link_categories"] = ("experiences", "cases")
        self.assertTrue(condition_hit(cond, linked))
        unlinked = memory()
        unlinked["link_categories"] = ("cases",)
        self.assertFalse(condition_hit(cond, unlinked))
        self.assertFalse(condition_hit(cond, memory()))

    def test_chars_bounds(self):
        self.assertTrue(condition_hit(Condition(chars_lt=2000), memory(chars=1200)))
        self.assertFalse(condition_hit(Condition(chars_lt=1000), memory(chars=1200)))
        self.assertTrue(condition_hit(Condition(chars_gt=500), memory(chars=1200)))

    def test_multi_rule_match(self):
        """一条记忆同时命中租户规则和项目规则是正常的——这正是「多写」的来源。"""
        rules = compile_rules([
            {"id": "tenant-anta", "tenants": ["安踏"], "output": "projects/x",
             "members": {"alice": "write"}, "match": {"title_contains": ["安踏"]}},
            {"id": "ai-peilian", "tenants": ["安踏", "福耀"],
             "output": "projects/AI陪练", "members": {"alice": "write"},
             "match": {"text_contains": ["陪练"]}},
        ])
        hits = match_rules(rules, memory(title="安踏 AI陪练 需求确认"))
        self.assertEqual([r.id for r in hits], ["tenant-anta", "ai-peilian"])

    def test_disabled_rule_never_hits(self):
        rule = compile_rule(anta_rule(enabled=False))
        self.assertEqual(match_rules([rule], memory(title="安踏项目A")), [])


class AclEntriesTests(unittest.TestCase):
    def test_admin_is_manage_backstop(self):
        """成员全离职时目录不能锁死，admin 必须留 manage 兜底。"""
        entries = compile_rule(anta_rule()).acl_entries()
        self.assertIn({"principal": "user:alice", "level": "manage"}, entries)

    def test_same_principal_keeps_highest_level(self):
        """同一 principal 出现两条时实际生效取最高级，界面上会显示成「自定义」。"""
        rule = compile_rule(anta_rule(admin="bob",
                                      members={"bob": "read", "alice": "write"}))
        entries = {e["principal"]: e["level"] for e in rule.acl_entries()}
        self.assertEqual(entries["user:bob"], "manage")

    def test_entries_are_sorted_for_idempotence(self):
        entries = compile_rule(anta_rule()).acl_entries()
        principals = [e["principal"] for e in entries]
        self.assertEqual(principals, sorted(principals))


class ValidateTests(unittest.TestCase):
    def test_valid_rule_passes(self):
        self.assertEqual(validate_rule(anta_rule()), [])

    def test_bad_id_rejected(self):
        """id 不合法会让记账串号，必须在保存前拦住。"""
        self.assertTrue(validate_rule(anta_rule(id="AI陪练!!")))

    def test_output_cannot_escape(self):
        self.assertTrue(validate_rule(anta_rule(output="../../etc")))
        self.assertTrue(validate_rule(anta_rule(output="/abs/path")))

    def test_empty_match_rejected(self):
        """match 为空 = 命中全池，属于配错，不能静默放行。"""
        self.assertTrue(validate_rule(anta_rule(match={}, any_of=[])))

    def test_no_members_rejected(self):
        self.assertTrue(validate_rule(anta_rule(members={}, admin="")))

    def test_bad_level_rejected(self):
        self.assertTrue(validate_rule(anta_rule(members={"bob": "owner"})))


class SpaceUriTests(unittest.TestCase):
    def test_uri_uses_injected_renderer(self):
        """纯函数：URI 拼接由调用方注入，本模块不依赖 OVClient。"""
        rule = compile_rule(anta_rule())
        uri = rule_space_uri(lambda tenant, *parts: f"viking://resources/tenants/{tenant}/{parts[0]}",
                             "安踏", rule)
        self.assertEqual(uri, "viking://resources/tenants/安踏/projects/安踏项目A")


if __name__ == "__main__":
    unittest.main()
