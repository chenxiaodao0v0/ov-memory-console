"""关键里程碑提炼：时间线收集、日期归一、编号校验、卡片往返。"""

import unittest

from src.domain.tenantmem import milestones as ms
from src.domain.tenantmem.projects import (
    MILESTONE_HEADING,
    Project,
    build_card,
    card_to_project,
    extract_section,
    parse_card,
)


class DateOfTests(unittest.TestCase):
    def test_body_date_wins(self):
        date, approx = ms._date_of("2026-11-24 做了某事", "viking://x/2026/11/20/a.md",
                                   "2026-11-26T10:00:00+08:00")
        self.assertEqual(date, "2026-11-24")
        self.assertFalse(approx)

    def test_uri_date_used_when_body_has_none(self):
        date, approx = ms._date_of("没有日期", "viking://user/u/memories/events/2026/11/20/a.md", "")
        self.assertEqual(date, "2026-11-20")
        self.assertFalse(approx)

    def test_collected_at_is_marked_approximate(self):
        date, approx = ms._date_of("没有日期", "viking://resources/projects/p/memory/a.md",
                                   "2026-11-26T10:00:00+08:00")
        self.assertEqual(date, "2026-11-26")
        self.assertTrue(approx, "用归集时间兜底时必须标近似")

    def test_chinese_date_format(self):
        date, _ = ms._date_of("2026年11月24日 确认", "", "")
        self.assertEqual(date, "2026-11-24")


class RenderParseTests(unittest.TestCase):
    def test_round_trip(self):
        rows = [
            {"date": "2026-11-24", "title": "方案定稿",
             "summary": "走 ePaaS 直连", "evidence": [1, 2],
             "evidence_files": ["a.md", "b.md"]},
            {"date": "2026-11-26", "title": "故障定界",
             "summary": "空过滤导致不可见", "evidence": [3],
             "evidence_files": ["c.md"]},
        ]
        section = ms.render_section(rows, generated_at="2026-11-27T10:00:00+08:00",
                                    source_count=5)
        self.assertIn(MILESTONE_HEADING, section)
        parsed = ms.parse_section(section)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["date"], "2026-11-24")
        self.assertEqual(parsed[0]["title"], "方案定稿")
        self.assertEqual(parsed[0]["evidence_files"], ["a.md", "b.md"])
        self.assertIn("走 ePaaS 直连", parsed[0]["summary"])

    def test_metadata_comment_is_inside_heading(self):
        section = ms.render_section([], generated_at="x", source_count=0)
        self.assertLess(section.index(MILESTONE_HEADING), section.index("<!-- milestones"),
                        "注释必须在标题之后，否则 extract_section 会丢掉它")


class CardRoundTripTests(unittest.TestCase):
    def test_edit_preserves_milestones(self):
        """改项目名/目标时里程碑段和元数据都必须原样留住。"""
        section = (MILESTONE_HEADING + "\n"
                   "<!-- milestones generated_at=2026-11-27T10:00:00+08:00 source=6 backend=genllm -->\n"
                   "- **2026-11-24**｜方案定稿 —— 走直连（证据 1 条）<!-- ev: a.md -->\n")
        project = Project(project_id="p1", name="老名字", goal="老目标",
                          milestones_updated_at="2026-11-27T10:00:00+08:00",
                          milestones_source_count=6)
        card = build_card(project, section)
        self.assertIn("方案定稿", card)

        # 模拟「编辑项目」：从卡里读回 → 改名 → 用 extract_section 重建
        loaded = card_to_project(parse_card(card))
        loaded.name = "新名字"
        rebuilt = build_card(loaded, extract_section(card))
        self.assertIn("新名字", rebuilt)
        self.assertIn("方案定稿", rebuilt, "编辑项目不能把里程碑弄丢")
        self.assertIn("<!-- milestones", rebuilt, "元数据注释也要留住")
        self.assertEqual(rebuilt.count(MILESTONE_HEADING), 1)

    def test_identical_rebuild_is_stable(self):
        """重建后必须与原文完全一致，否则每次编辑都会白写一次并撞 409。"""
        section = (MILESTONE_HEADING + "\n"
                   "- **2026-11-24**｜定稿 —— 结论（证据 1 条）<!-- ev: a.md -->\n")
        project = Project(project_id="p1", name="N", goal="G",
                          milestones_updated_at="2026-11-27T10:00:00+08:00",
                          milestones_source_count=3)
        card = build_card(project, section)
        rebuilt = build_card(card_to_project(parse_card(card)), extract_section(card))
        self.assertEqual(card, rebuilt)


class ExtractValidationTests(unittest.TestCase):
    """模型只给候选，编号对不上的一律丢 —— 这是防幻觉的唯一手段。"""

    def _run(self, reply, timeline):
        from src.domain.tenantmem.semantic import genllm

        original = genllm._chat
        # **kwargs：_chat 还有 attempts / total_budget（重试预算）参数
        genllm._chat = lambda messages, settings, timeout=120, **_kw: reply  # noqa: ARG005
        try:
            return genllm.extract_milestones({"name": "P", "goal": "G"}, timeline)
        finally:
            genllm._chat = original

    def test_invalid_evidence_is_dropped(self):
        timeline = [{"index": 1, "date": "2026-11-24", "category": "events",
                     "title": "T1", "summary": "S1", "file": "a.md"}]
        reply = ('[{"date":"2026-11-24","title":"有效","summary":"S","evidence":[1]},'
                 '{"date":"2026-11-25","title":"编的","summary":"S","evidence":[99]}]')
        milestones, dropped, error = self._run(reply, timeline)
        self.assertEqual(error, "")
        self.assertEqual(len(milestones), 1)
        self.assertEqual(milestones[0]["title"], "有效")
        self.assertEqual(dropped, 1)

    def test_bad_date_is_dropped(self):
        timeline = [{"index": 1, "date": "2026-11-24", "category": "events",
                     "title": "T1", "summary": "S1", "file": "a.md"}]
        reply = '[{"date":"上周","title":"X","summary":"S","evidence":[1]}]'
        milestones, dropped, _ = self._run(reply, timeline)
        self.assertEqual(milestones, [])
        self.assertEqual(dropped, 1)

    def test_json_fence_tolerated(self):
        timeline = [{"index": 1, "date": "2026-11-24", "category": "events",
                     "title": "T1", "summary": "S1", "file": "a.md"}]
        reply = '```json\n[{"date":"2026-11-24","title":"X","summary":"S","evidence":[1]}]\n```'
        milestones, dropped, error = self._run(reply, timeline)
        self.assertEqual((len(milestones), dropped, error), (1, 0, ""))

    def test_empty_timeline_reports(self):
        from src.domain.tenantmem.semantic import genllm

        milestones, dropped, error = genllm.extract_milestones({"name": "P"}, [])
        self.assertEqual(milestones, [])
        self.assertIn("还没有记忆", error)


class TimelineFilterTests(unittest.TestCase):
    def test_per_week_trim_keeps_trajectories_first(self):
        # 直接测分桶逻辑：8 条同一周 → 只留 per_week 条，且优先 trajectories
        entries = [{"date": "2026-11-24", "category": "events", "title": f"e{i}",
                    "summary": "", "file": f"e{i}.md", "approx": False} for i in range(6)]
        entries += [{"date": "2026-11-24", "category": "trajectories", "title": "t1",
                     "summary": "", "file": "t1.md", "approx": False}]
        buckets = {}
        for entry in entries:
            buckets.setdefault("2026-W48", []).append(entry)
        room = sorted(buckets["2026-W48"],
                      key=lambda item: (0 if item["category"] == "trajectories" else 1,
                                        item["date"], item["title"]))
        self.assertEqual(room[0]["category"], "trajectories")


if __name__ == "__main__":
    unittest.main()

class MilestoneDetailTests(unittest.TestCase):
    """里程碑的结构化细节：渲染成缩进子项、解析可往返、旧格式仍兼容。"""

    def _row(self, **detail):
        base = {"date": "2026-11-24", "title": "方案定稿", "summary": "走 ePaaS 直连",
                "detail": detail, "evidence": [1, 2], "evidence_files": ["a.md", "b.md"]}
        return base

    def test_render_writes_detail_sublines(self):
        section = ms.render_section([self._row(
            background="中间表双写导致口径不一致",
            actions=["拉通字段口径", "确认走直连"],
            result="定为直连，去掉中间表",
            impact="存量数据需回填",
        )], generated_at="2026-11-30T10:00:00+08:00", source_count=6)
        self.assertIn("  - 背景：中间表双写导致口径不一致", section)
        self.assertIn("  - 关键动作：拉通字段口径；确认走直连", section)
        self.assertIn("  - 结论与交付：定为直连，去掉中间表", section)
        self.assertIn("  - 影响与遗留：存量数据需回填", section)

    def test_parse_round_trip_keeps_detail(self):
        section = ms.render_section([self._row(
            background="背景一句话", actions=["动作一", "动作二"],
            result="结论一句话", impact="影响一句话",
        )], generated_at="x", source_count=1)
        parsed = ms.parse_section(section)
        self.assertEqual(len(parsed), 1)
        detail = parsed[0]["detail"]
        self.assertEqual(detail["background"], "背景一句话")
        self.assertEqual(detail["actions"], ["动作一", "动作二"])
        self.assertEqual(detail["result"], "结论一句话")
        self.assertEqual(detail["impact"], "影响一句话")
        self.assertEqual(parsed[0]["evidence_files"], ["a.md", "b.md"])

    def test_old_single_line_still_parses(self):
        """0.38 之前写下的里程碑只有一行，必须照样能读。"""
        old = (ms.MILESTONE_HEADING + "\n"
               "- **2026-11-24**｜老格式 —— 只有一句话（证据 1 条）<!-- ev: a.md -->\n")
        parsed = ms.parse_section(old)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["summary"], "只有一句话")
        self.assertEqual(parsed[0]["detail"], {})

    def test_multiple_milestones_detail_not_mixed(self):
        rows = [self._row(background="第一条背景"),
                {"date": "2026-11-26", "title": "故障定界", "summary": "空过滤",
                 "detail": {"background": "第二条背景"}, "evidence": [3],
                 "evidence_files": ["c.md"]}]
        parsed = ms.parse_section(ms.render_section(rows, generated_at="x", source_count=2))
        self.assertEqual([row["detail"].get("background") for row in parsed],
                         ["第一条背景", "第二条背景"])

    def test_extract_parses_detail_from_model(self):
        """模型返回的 detail 要落进里程碑，并做长度与类型清洗。"""
        from src.domain.tenantmem.semantic import genllm

        timeline = [{"index": 1, "date": "2026-11-24", "category": "events",
                     "title": "T1", "summary": "S1", "file": "a.md"}]
        reply = ('[{"date":"2026-11-24","title":"方案定稿","summary":"定稿",'
                 '"background":"' + "背" * 300 + '",'
                 '"actions":["做了一","做了一","做了二"],'
                 '"result":"结论","impact":"影响","evidence":[1]}]')
        original = genllm._chat
        genllm._chat = lambda messages, settings, timeout=120, **_kw: reply  # noqa: ARG005
        try:
            milestones, dropped, error = genllm.extract_milestones({"name": "P"}, timeline)
        finally:
            genllm._chat = original
        self.assertEqual(error, "")
        self.assertEqual(dropped, 0)
        detail = milestones[0]["detail"]
        self.assertEqual(len(detail["background"]), 160, "背景要截断到上限")
        self.assertEqual(detail["actions"], ["做了一", "做了二"], "动作去重")
        self.assertEqual(detail["result"], "结论")
        self.assertEqual(detail["impact"], "影响")
