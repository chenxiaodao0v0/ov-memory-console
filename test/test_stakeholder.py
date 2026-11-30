"""干系人判定：模型挑 + 正文验 + 标题/摘要命中补强。"""

import unittest

from src.domain.tenantmem.project_service import _verify_stakeholders

# 测试里自带词表，不依赖运行环境的租户配置
TENANTS = {
    "乐高": ["lego"],
    "喜茶": ["heytea"],
    "波司登": ["bsd"],
    "宝胜": ["ps"],
}
CARDS = ("乐高", "喜茶", "波司登")


class StakeholderVerifyTests(unittest.TestCase):
    def test_model_pick_kept_when_body_has_name(self):
        value, _ = _verify_stakeholders("标题", "摘要", "正文提到喜茶的报名",
                                        "喜茶", CARDS, TENANTS)
        self.assertEqual(value, "喜茶")

    def test_model_pick_dropped_when_name_absent(self):
        """模型不确定时会把项目全部客户列出来，没有正文证据的一律丢。"""
        value, _ = _verify_stakeholders("标题", "摘要", "和客户无关的正文",
                                        "乐高、喜茶、波司登", CARDS, TENANTS)
        self.assertEqual(value, "")

    def test_title_hit_added_even_if_model_declined(self):
        """实测有记忆标题就叫「TeamRD-星巴克待办适配改动回滚」，模型却返回空。"""
        value, _ = _verify_stakeholders("喜茶报名付费回调", "摘要", "正文",
                                        "", CARDS, TENANTS)
        self.assertEqual(value, "喜茶")

    def test_summary_hit_added_even_if_model_declined(self):
        value, _ = _verify_stakeholders("标题", "本次是波司登的库存联调", "正文",
                                        "", CARDS, TENANTS)
        self.assertEqual(value, "波司登")

    def test_body_only_mention_still_needs_model(self):
        """只在正文深处顺带提一句，不补 —— 否则多客户项目会被误标。"""
        value, _ = _verify_stakeholders("标题", "摘要", "正文顺带提到喜茶一句",
                                        "", CARDS, TENANTS)
        self.assertEqual(value, "")

    def test_multiple_hits_follow_card_order(self):
        value, _ = _verify_stakeholders("乐高与喜茶的对账", "摘要", "正文",
                                        "", CARDS, TENANTS)
        self.assertEqual(value, "乐高、喜茶")

    def test_aliases_count_as_evidence(self):
        value, _ = _verify_stakeholders("heytea payment callback", "摘要", "正文",
                                        "", CARDS, TENANTS)
        self.assertEqual(value, "喜茶")

    def test_ascii_alias_uses_word_boundary(self):
        """宝胜别名是两字母 `ps`，不能命中 snapshot。"""
        value, _ = _verify_stakeholders("snapshot 说明", "摘要", "正文",
                                        "宝胜", CARDS, TENANTS)
        self.assertEqual(value, "", "ps 不该从 snapshot 里命中")
        value, _ = _verify_stakeholders("tenant ps 课程", "摘要", "正文",
                                        "宝胜", CARDS, TENANTS)
        self.assertEqual(value, "")

    def test_claimed_customer_not_in_card_ignored(self):
        value, _ = _verify_stakeholders("标题", "摘要", "正文提到宝胜", "宝胜",
                                        CARDS, TENANTS)
        self.assertEqual(value, "", "不在卡片客户列表里的名字不能成为干系人")

    def test_unlisted_reports_customer_missing_from_card(self):
        """正文提到、但项目卡没配的客户要报出来，供管理员补配。"""
        _, unlisted = _verify_stakeholders("标题", "摘要", "这次是宝胜的联调",
                                           "", CARDS, TENANTS)
        self.assertEqual(unlisted, ("宝胜",))


if __name__ == "__main__":
    unittest.main()
