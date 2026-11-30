"""案例里「关联经验」的相对链接解析。

踩过的坑：案例正文写的是 `../experiences/xxx.md`，而真实文件叫 `TeamRD-xxx.md`。
按链接直接拼 URI 会 404，导致案例包生成时经验一条都读不到（预览里显示「经验 0」）。
"""

import unittest

from src.domain.compose import _experience_index, _resolve_experience

BASE = "viking://user/alice/memories"
INDEX = {
    "TeamRD-ai_sparring_duration_report_system_analysis":
        f"{BASE}/experiences/TeamRD-ai_sparring_duration_report_system_analysis.md",
    "TeamRD-学习计划封面随机取预设改造":
        f"{BASE}/experiences/TeamRD-学习计划封面随机取预设改造.md",
    "shared_upload_endpoint_image": f"{BASE}/experiences/shared_upload_endpoint_image.md",
}


class ResolveExperienceTests(unittest.TestCase):
    def test_exact_name_resolves(self):
        candidate = f"{BASE}/experiences/shared_upload_endpoint_image.md"
        self.assertEqual(_resolve_experience(candidate, INDEX), candidate)

    def test_missing_prefix_resolves_by_suffix(self):
        candidate = f"{BASE}/experiences/ai_sparring_duration_report_system_analysis.md"
        self.assertEqual(_resolve_experience(candidate, INDEX),
                         INDEX["TeamRD-ai_sparring_duration_report_system_analysis"])

    def test_chinese_name_without_prefix(self):
        candidate = f"{BASE}/experiences/学习计划封面随机取预设改造.md"
        self.assertEqual(_resolve_experience(candidate, INDEX),
                         INDEX["TeamRD-学习计划封面随机取预设改造"])

    def test_unknown_name_kept_as_is(self):
        candidate = f"{BASE}/experiences/not_exists.md"
        self.assertEqual(_resolve_experience(candidate, INDEX), candidate)

    def test_non_markdown_kept_as_is(self):
        candidate = f"{BASE}/experiences/report.json"
        self.assertEqual(_resolve_experience(candidate, INDEX), candidate)


class FakeClient:
    def __init__(self, items):
        self._items = items

    def list_memories(self, user, category):
        return self._items


class ExperienceIndexTests(unittest.TestCase):
    def test_index_maps_file_stem_to_uri(self):
        items = [{"uri": f"{BASE}/experiences/TeamRD-a.md"},
                 {"uri": f"{BASE}/experiences/TeamRD-b.md"},
                 {"uri": f"{BASE}/experiences/README.txt"}]
        index = _experience_index(FakeClient(items), "alice")
        self.assertEqual(index, {
            "TeamRD-a": f"{BASE}/experiences/TeamRD-a.md",
            "TeamRD-b": f"{BASE}/experiences/TeamRD-b.md",
        })


if __name__ == "__main__":
    unittest.main()
