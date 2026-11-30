"""项目记忆列表分页：只读当前页的文件，按 modTime 倒序；按干系人筛选在分页之前。"""

import unittest

from src.domain.tenantmem.projects import MEMORY_PAGE_SIZE, MEMORY_PAGE_SIZE_MAX
from src.views.projectviews import _TENANT_CACHE, _memories


def _header(name: str, owner: str = "alice", tenant: str = "星巴克") -> str:
    return (f"<!-- memory-meta\n owner: {owner}\n source: viking://user/{owner}/memories/cases/{name}\n"
            f" category: cases\n tenant: {tenant}\n collected_at: 2026-11-2{len(name) % 9}T10:00:00+08:00\n-->\n"
            f"# {name}\n\n正文 {name}\n")


class FakeClient:
    """只实现 _memories 用到的两个方法。"""

    def __init__(self, count: int, tenant: str = "星巴克"):
        self.count = count
        self.tenant = tenant
        self.reads: list[str] = []

    def list_tree(self, key, uri):
        # modTime 递增：i 越大越新，倒序后第 1 条应是 i=count-1
        return [{"uri": f"{uri}/m{i:02d}.md", "rel_path": f"m{i:02d}.md",
                 "isDir": False, "modTime": f"2026-11-{(i % 28) + 1:02d}T10:00:00Z"}
                for i in range(self.count)]

    def read_uri(self, key, uri):
        self.reads.append(uri)
        name = uri.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return _header(name, tenant=self.tenant)


class MemoryPaginationTests(unittest.TestCase):
    def setUp(self):
        _TENANT_CACHE.clear()

    def test_default_page_reads_only_one_page(self):
        client = FakeClient(25)
        items, total, all_total = _memories(client, "k", "p1")
        self.assertEqual(all_total, 25, "全部总数应覆盖所有文件")
        self.assertEqual(total, 25, "未筛选时筛选后总数 = 全部")
        self.assertEqual(len(items), MEMORY_PAGE_SIZE, "默认只返回一页")
        self.assertEqual(len(client.reads), MEMORY_PAGE_SIZE, "只读了这一页的文件")

    def test_second_page_offset(self):
        client = FakeClient(25)
        items, total, _all = _memories(client, "k", "p1", offset=MEMORY_PAGE_SIZE,
                                       limit=MEMORY_PAGE_SIZE)
        self.assertEqual(total, 25)
        self.assertEqual(len(items), 25 - MEMORY_PAGE_SIZE)
        self.assertEqual(len(client.reads), 5, "第二页只读剩下的 5 条")

    def test_sorted_by_mod_time_desc(self):
        client = FakeClient(5)
        items, _total, _all = _memories(client, "k", "p1", offset=0, limit=5)
        self.assertEqual(len(items), 5)
        # m04 的 modTime 是 2026-11-05，应排第一（倒序）
        self.assertIn("m04", items[0]["uri"])

    def test_offset_beyond_total_returns_empty(self):
        client = FakeClient(3)
        items, total, _all = _memories(client, "k", "p1", offset=10)
        self.assertEqual((items, total), ([], 3))

    def test_page_size_limits_sane(self):
        self.assertLessEqual(MEMORY_PAGE_SIZE, MEMORY_PAGE_SIZE_MAX)
        self.assertGreater(MEMORY_PAGE_SIZE, 0)


class StakeholderFilterTests(unittest.TestCase):
    """按干系人筛选：过滤在分页之前，且返回「全部总数」供界面显示。"""

    def setUp(self):
        _TENANT_CACHE.clear()

    def test_filter_keeps_only_matching(self):
        client = FakeClient(6)
        items, total, all_total = _memories(client, "k", "p1", stakeholder="星巴克")
        self.assertEqual(all_total, 6)
        self.assertEqual(total, 6, "测试桩里每条 tenant 都是星巴克")
        self.assertTrue(all(item["stakeholder"] == "星巴克" for item in items))

    def test_filter_generic_when_tenant_empty(self):
        client = FakeClient(4, tenant="")
        items, total, _all = _memories(client, "k", "p1", stakeholder="__generic__")
        self.assertEqual(total, 4)
        self.assertEqual(len(items), 4)

    def test_filter_no_match_returns_empty_but_all_total(self):
        client = FakeClient(3)
        items, total, all_total = _memories(client, "k", "p1", stakeholder="不存在的客户")
        self.assertEqual((items, total, all_total), ([], 0, 3))

    def test_filter_paginates_after_filtering(self):
        client = FakeClient(9)
        items, total, _all = _memories(client, "k", "p1", stakeholder="星巴克",
                                       offset=0, limit=2)
        self.assertEqual(total, 9, "总数是过滤后的总数，不是每页条数")
        self.assertEqual(len(items), 2)


if __name__ == "__main__":
    unittest.main()
