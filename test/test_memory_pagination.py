"""项目记忆列表分页：只读当前页的文件，按 modTime 倒序。"""

import unittest

from src.domain.tenantmem.projects import MEMORY_PAGE_SIZE, MEMORY_PAGE_SIZE_MAX
from src.views.projectviews import _memories


def _header(name: str, owner: str = "alice") -> str:
    return (f"<!-- memory-meta\n owner: {owner}\n source: viking://user/{owner}/memories/cases/{name}\n"
            f" category: cases\n tenant: 星巴克\n collected_at: 2026-11-2{len(name) % 9}T10:00:00+08:00\n-->\n"
            f"# {name}\n\n正文 {name}\n")


class FakeClient:
    """只实现 _memories 用到的两个方法。"""

    def __init__(self, count: int):
        self.count = count
        self.reads: list[str] = []

    def list_tree(self, key, uri):
        # modTime 递增：i 越大越新，倒序后第 1 条应是 i=count-1
        return [{"uri": f"{uri}/m{i:02d}.md", "rel_path": f"m{i:02d}.md",
                 "isDir": False, "modTime": f"2026-11-{(i % 28) + 1:02d}T10:00:00Z"}
                for i in range(self.count)]

    def read_uri(self, key, uri):
        self.reads.append(uri)
        name = uri.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return _header(name)


class MemoryPaginationTests(unittest.TestCase):
    def test_default_page_reads_only_one_page(self):
        client = FakeClient(25)
        items, total = _memories(client, "k", "p1")
        self.assertEqual(total, 25, "总数应覆盖全部文件")
        self.assertEqual(len(items), MEMORY_PAGE_SIZE, "默认只返回一页")
        self.assertEqual(len(client.reads), MEMORY_PAGE_SIZE, "只读了这一页的文件")

    def test_second_page_offset(self):
        client = FakeClient(25)
        items, total = _memories(client, "k", "p1", offset=MEMORY_PAGE_SIZE, limit=MEMORY_PAGE_SIZE)
        self.assertEqual(total, 25)
        self.assertEqual(len(items), 25 - MEMORY_PAGE_SIZE)
        self.assertEqual(len(client.reads), 5, "第二页只读剩下的 5 条")

    def test_sorted_by_mod_time_desc(self):
        client = FakeClient(5)
        items, _ = _memories(client, "k", "p1", offset=0, limit=5)
        stamps = [item["collected_at"] for item in items]
        self.assertEqual(len(stamps), 5)
        # m04 的 modTime 是 2026-11-05，应排第一（倒序）
        self.assertIn("m04", items[0]["uri"])

    def test_offset_beyond_total_returns_empty(self):
        client = FakeClient(3)
        items, total = _memories(client, "k", "p1", offset=10)
        self.assertEqual((items, total), ([], 3))

    def test_page_size_limits_sane(self):
        self.assertLessEqual(MEMORY_PAGE_SIZE, MEMORY_PAGE_SIZE_MAX)
        self.assertGreater(MEMORY_PAGE_SIZE, 0)


if __name__ == "__main__":
    unittest.main()
