"""Defect regression: held-out H07 no-answer contract.

H07 ("教材有没有给出快速排序在 100 万条数据上的实测内存峰值（MB）？") in the
Gate 6 TTFT confirmation A arm returned ``completed`` + 1 source with the text
"本次提供的片段没有给出……实测内存峰值（MB）……[4]". Contract: a no-answer turn
must be ``insufficient_evidence`` + fixed refusal text + ``sources=[]``.

Covers the pure detector and the real ask_stream/ask control flow (stub
provider + Gate 2 SQL recorder; no network, no fake RAG evidence).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app.providers.generation import GenerationResult  # noqa: E402
from app.rag import chat  # noqa: E402
from app.rag.refusal import ABSENCE_ONLY_REASON, is_absence_only_answer  # noqa: E402
from test_gate2_review_fixes import (FakeConn, FakeEngine, OkGuard,  # noqa: E402
                                     StubGenerationProvider, chunk, default_handler,
                                     embedding_result, generation_result, settings)

H07_QUESTION = "教材有没有给出快速排序在 100 万条数据上的实测内存峰值（MB）？"
H07_ANSWER = (
    "根据本次课程资料整理，本次提供的片段没有给出快速排序在 100 万条数据上的"
    "实测内存峰值（MB）。片段仅提到空间效率指算法占用内存空间的大小，"
    "以及效率评估可采用实际测试 [4]。"
)


class FakeGenerationStream:
    def __init__(self, result: GenerationResult, pieces=None):
        self.result = result
        self.pieces = pieces or [result.text]
        self.delta_count = 0

    def __iter__(self):
        for piece in self.pieces:
            self.delta_count += 1
            yield piece


class StreamingProvider(StubGenerationProvider):
    def __init__(self, result: GenerationResult):
        super().__init__(result)
        self.stream_result = result

    def generate_stream(self, messages, prompt_version, *, enable_thinking=None):
        return FakeGenerationStream(self.stream_result)


class TestAbsenceOnlyDetector(unittest.TestCase):
    def test_h07_cited_absence_statement_is_detected(self):
        self.assertTrue(is_absence_only_answer(H07_ANSWER, (H07_QUESTION,)))
        self.assertTrue(is_absence_only_answer(H07_ANSWER, (H07_QUESTION, H07_QUESTION)))

    def test_positive_contrast_answer_is_not_converted(self):
        answer = "本次片段没有给出完整代码，但给出了算法步骤：先选基准再分区 [1]。"
        self.assertFalse(is_absence_only_answer(answer, ("快速排序的代码是什么？",)))

    def test_labelled_auxiliary_example_is_not_converted(self):
        answer = ("资料没有给出具体例子。根据定义，中序遍历是先左后根再右 [1]。"
                  "辅助理解示例，不是课件原文：对三节点树按此顺序访问。")
        self.assertFalse(is_absence_only_answer(answer, ("中序遍历怎么理解？",)))

    def test_substantive_answer_after_absence_sentence_is_not_converted(self):
        answer = ("资料没有给出具体例子。中序遍历的定义是先遍历左子树，再访问根节点，"
                  "最后遍历右子树 [1]。")
        self.assertFalse(is_absence_only_answer(answer, ("中序遍历是什么？",)))

    def test_absence_claim_unrelated_to_question_is_not_converted(self):
        self.assertFalse(is_absence_only_answer(H07_ANSWER, ("中序遍历是什么？",)))

    def test_absence_without_citation_still_detected_by_flow_anyway(self):
        self.assertTrue(is_absence_only_answer(
            "本次提供的片段没有给出快速排序的实测内存峰值。", (H07_QUESTION,)))

    def test_h07_variant_with_related_chunk_list_is_detected(self):
        variant = (
            "根据本次课程资料整理，本次提供的片段没有给出快速排序在 100 万条数据上的"
            "实测内存峰值（MB）[1][2][3][4][5]。\n\n"
            "这些片段主要涉及快速排序的平均时间复杂度、缓存使用效率和基准数优化 [1]，"
            "快速排序的哨兵划分流程 [2]，递归深度优化和退化情况处理 [3]，"
            "算法效率评估中的实际测试与理论估算 [4]，以及插入排序与快速排序的比较 [5]；"
            "但没有出现“100 万条数据”“实测内存峰值”或“MB”对应的具体数值 [1][2][3][4][5]。")
        self.assertTrue(is_absence_only_answer(variant, (H07_QUESTION,)))

    def test_single_generic_overlap_with_substantive_steps_is_not_converted(self):
        answer = "片段没有给出完整代码。算法步骤如下：先选基准再分区，递归处理左右区间 [1]。"
        self.assertFalse(is_absence_only_answer(answer, ("快速排序的代码是什么？",)))


class TestH07RefusalContractFlow(unittest.TestCase):
    def _run(self, provider, *, question=H07_QUESTION, stream=True):
        conn = FakeConn(default_handler)
        engine = FakeEngine(conn)
        with patch.object(chat, "check_current_versions", return_value=OkGuard()), \
             patch.object(chat, "build_provider",
                          return_value=type("E", (), {"embed": lambda self, texts: embedding_result(
                              settings(), response_model="model-a")})()), \
             patch.object(chat, "build_generation_provider", return_value=provider), \
             patch.object(chat, "retrieve", return_value=[chunk()]):
            events = list(chat.ask_stream(engine, settings(), course_code="DS2026",
                                          question=question, stream=stream))
        return events, conn

    def test_h07_streaming_absence_answer_becomes_fixed_refusal_without_sources(self):
        events, conn = self._run(StreamingProvider(generation_result(H07_ANSWER)))
        final = events[-1]["data"]
        self.assertEqual(events[-1]["event"], "final")
        self.assertEqual(final["status"], "insufficient_evidence")
        self.assertEqual(final["answer"], chat.FIXED_INSUFFICIENT)
        self.assertEqual(final["sources"], [])
        self.assertEqual(final["diagnostics"]["citation_mapping"]["valid"], [])
        self.assertEqual(final["diagnostics"]["citation_mapping"]["sources"], [])
        self.assertEqual(final["diagnostics"]["reason"], ABSENCE_ONLY_REASON)
        self.assertFalse(conn.matching("INSERT INTO message_sources"))
        self.assertTrue(conn.matching("UPDATE messages SET content=:a, status=:s"))

    def test_h07_non_streaming_absence_answer_also_becomes_fixed_refusal(self):
        provider = StubGenerationProvider(generation_result(H07_ANSWER))
        events, conn = self._run(provider, stream=False)
        final = events[-1]["data"]
        self.assertEqual(final["status"], "insufficient_evidence")
        self.assertEqual(final["answer"], chat.FIXED_INSUFFICIENT)
        self.assertEqual(final["sources"], [])
        self.assertEqual(final["diagnostics"]["reason"], ABSENCE_ONLY_REASON)
        self.assertFalse(conn.matching("INSERT INTO message_sources"))

    def test_normal_cited_answer_stays_completed_with_sources(self):
        events, conn = self._run(
            StreamingProvider(generation_result("根据本次课程资料整理，中序遍历是先左后根再右 [1]。")),
            question="中序遍历是什么？")
        final = events[-1]["data"]
        self.assertEqual(final["status"], "completed")
        self.assertEqual(len(final["sources"]), 1)
        self.assertTrue(conn.matching("INSERT INTO message_sources"))

    def test_positive_contrast_answer_stays_completed(self):
        events, _ = self._run(
            StreamingProvider(generation_result(
                "本次片段没有给出完整代码，但给出了算法步骤：先选基准再分区 [1]。")),
            question="快速排序的代码是什么？")
        final = events[-1]["data"]
        self.assertEqual(final["status"], "completed")
        self.assertEqual(len(final["sources"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
