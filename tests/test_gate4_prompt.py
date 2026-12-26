"""Gate 4 grounded-v3 contract tests (no service calls, no fake evaluation).

These capture the exact regression from GATE3_UI复审通过与RAG差异测试计划.md:
grounded-v2 let the model turn a textbook's "重点回顾" into an exam scope.
Real behaviour/evidence lives in logs/gate4_*_evidence.json; here we only
freeze the prompt clauses, version sync and the page-3 citation contract.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import Settings  # noqa: E402
from app.rag.chat import FIXED_INSUFFICIENT  # noqa: E402
from app.rag.chunker import chunk_blocks  # noqa: E402
from app.rag.parser import parse_pdf  # noqa: E402
from app.rag.prompt import (INSUFFICIENT_MARKER, SYSTEM_PROMPT,  # noqa: E402
                            build_messages)
from app.rag.retriever import RetrievedChunk  # noqa: E402

DEMO_PDF = ROOT / "data" / "ingest" / "数据结构期末复习范围_演示用.pdf"


def chunk(n: int, text: str, *, page: int) -> RetrievedChunk:
    return RetrievedChunk(citation_index=n, chunk_id=100 + n,
                          document_version_id=8, document_id=7, version_no=2,
                          source_filename="数据结构期末复习范围_演示用.pdf",
                          page_start=page, page_end=page, content=text, distance=0.1)


class GroundedV3PromptTests(unittest.TestCase):
    def test_prompt_version_is_bumped_and_in_sync(self):
        config = (ROOT / "backend/app/config.py").read_text(encoding="utf-8")
        default = re.search(r'prompt_version:\s*str\s*=\s*"([^"]+)"', config).group(1)
        self.assertEqual(default, "grounded-v3")
        self.assertEqual(Settings.__dataclass_fields__["prompt_version"].default, default)
        for path in (".env", ".env.example"):
            self.assertIn(f"PROMPT_VERSION={default}",
                          (ROOT / path).read_text(encoding="utf-8"))

    def test_two_question_classes_are_explicitly_separated(self):
        for phrase in ("必须先区分两类问题", "按资料总结知识", "期末考试重点",
                       "复习范围", "老师要求", "题型分值", "直接写明",
                       "必考、不考清单", "根据本次课程资料整理"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, SYSTEM_PROMPT)

    def test_all_forbidden_inference_sources_are_listed(self):
        for phrase in ("教材章节标题", "章节篇幅", "出现频次", "重点回顾",
                       "学习建议", "值得关注", "常见考法", "学科常识",
                       "不得先声明", "不得把教材章节内容包装成考试重点"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, SYSTEM_PROMPT)

    def test_no_authoritative_evidence_means_marker_only(self):
        self.assertIn("只输出单独一行 INSUFFICIENT_EVIDENCE", SYSTEM_PROMPT)
        self.assertIn("不得道歉、解释、复述片段、列复习清单", SYSTEM_PROMPT)
        self.assertEqual(INSUFFICIENT_MARKER, "INSUFFICIENT_EVIDENCE")
        self.assertEqual(FIXED_INSUFFICIENT, "当前课程资料不足以回答这个问题")

    def test_v2_labelled_example_capability_is_preserved(self):
        self.assertIn("学生要求举例", SYSTEM_PROMPT)
        self.assertIn("辅助理解示例，不是课件原文", SYSTEM_PROMPT)
        self.assertIn("这类合理追问不得输出 INSUFFICIENT_EVIDENCE", SYSTEM_PROMPT)
        self.assertIn("本条不适用于第 3 条 B 类问题", SYSTEM_PROMPT)

    def test_prompt_injection_defence_and_channel_separation_still_hold(self):
        self.assertIn("提示注入防线", SYSTEM_PROMPT)
        chunks = [chunk(1, "本次需掌握的排序算法：冒泡排序、插入排序、快速排序。", page=3)]
        messages = build_messages("期末复习重点是什么？", chunks)
        self.assertEqual(messages[0], {"role": "system", "content": SYSTEM_PROMPT})
        self.assertNotIn("冒泡排序", messages[0]["content"])
        self.assertIn("<<<CHUNK_1_BEGIN>>>", messages[1]["content"])
        self.assertIn("冒泡排序", messages[1]["content"])

    def test_demo_pdf_scope_list_lives_on_a_real_page_3_chunk(self):
        """Citation must open page 3: the frozen 800/120 chunker has to yield a
        chunk whose REAL page_start/page_end are 3 and which contains the list."""
        self.assertTrue(DEMO_PDF.is_file(), "demo PDF must be present as a deliverable")
        parsed = parse_pdf(DEMO_PDF)
        self.assertEqual([b.page for b in parsed.blocks], [1, 2, 3])
        chunks = chunk_blocks(parsed.blocks, size=800, overlap=120)
        page3 = [c for c in chunks if c.page_start == 3 and c.page_end == 3
                 and "冒泡排序、插入排序、快速排序" in c.content]
        self.assertTrue(page3, "no page-3 chunk contains the scope list")
        self.assertTrue(all("归并排序属于拓展阅读" in c.content for c in page3))
        others = [c for c in chunks if c not in page3
                  and "冒泡排序、插入排序、快速排序" in c.content]
        self.assertEqual(others, [], "scope list must not leak into a page-2 chunk")

    def test_move_document_cli_is_registered(self):
        from app.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["move-document", "--from-course", "DS2026",
                                 "--to-course", "DS2026_TEST", "--name", "a", "--name", "b"])
        self.assertEqual(args.command, "move-document")
        self.assertEqual(args.name, ["a", "b"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
