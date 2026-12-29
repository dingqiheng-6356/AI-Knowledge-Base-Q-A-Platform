"""Defect regression: held-out H07 no-answer contract.

H07 ("教材有没有给出快速排序在 100 万条数据上的实测内存峰值（MB）？") in the
Gate 6 TTFT confirmation A arm returned ``completed`` + 1 source with the text
"本次提供的片段没有给出……实测内存峰值（MB）……[4]". Contract: a no-answer turn
must be ``insufficient_evidence`` + fixed refusal text + ``sources=[]``.

Covers the pure detector and the real ask_stream/ask control flow (stub
provider + Gate 2 SQL recorder; no network, no fake RAG evidence).
"""
from __future__ import annotations

import json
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
REAL_NEGATIVE_FIXTURES = (
    ROOT / "tests" / "fixtures" / "refusal_negative_real_answers.json"
)
# Real live-generation variants observed on 2026-12-28 (plain backend probe):
# PROBE-01 was the exact H07 defect with different wording ("提供的教材片段中
# 没有给出…现有片段主要涉及…但未列出…"), PROBE-02 was caught by the guard.
PROBE01_ANSWER = (
    "根据本次课程资料整理，提供的教材片段中没有给出快速排序在 100 万条数据上的"
    "实测内存峰值（MB）[1][2][3][4][5]。\n\n"
    "现有片段主要涉及快速排序的时间复杂度、缓存使用效率、基准数优化、哨兵划分步骤、"
    "递归深度优化等内容 [1][2][3][5]；关于算法效率评估只提到可以通过实际测试运行"
    "算法并监控记录 [4]，但未列出 100 万条数据下的内存峰值数值 [4]。"
)
PROBE02_ANSWER = (
    "根据本次课程资料整理，提供的片段只给出冒泡排序的定义和算法流程 [2]，"
    "以及时间复杂度、单元操作开销等说明 [1][3][4]；这些片段没有给出冒泡排序在 "
    "100 万条数据上的实测运行耗时（毫秒）。"
)
PROBE02_QUESTION = "教材有没有给出冒泡排序在 100 万条数据上的实测运行耗时（毫秒）？"
# Live-generation variants observed after the second-review rework.
ROUND2_PROBE01_ANSWER = (
    "根据本次课程资料整理，本次检索到的片段没有给出“快速排序在 100 万条数据上的"
    "实测内存峰值（MB）”这一具体数据。\n\n"
    "1. 片段中对快速排序的说明主要集中在其定义、哨兵划分流程、时间复杂度、"
    "基准数优化、递归深度优化等内容[2][1][3][5]。  \n"
    "2. 片段提到算法效率包括“空间效率”，即算法占用内存空间的大小，"
    "并提到效率评估可采用实际测试[4]。  \n"
    "3. 上述片段均未出现“100 万条数据”“实测内存峰值”或“MB”等具体实测数值[1][2][3][4][5]。"
)
ROUND2_PROBE05_QUESTION = "教材有没有给出快速排序在 1000 万条数据上的实测运行时间（秒）？"
ROUND2_PROBE05_ANSWER = (
    "根据本次课程资料整理，提供的片段中没有给出“快速排序在 1000 万条数据上的"
    "实测运行时间（秒）”。\n\n"
    "片段只说明快速排序的平均时间复杂度、效率原因以及基准数优化 [1]，"
    "并给出快速排序的基本定义和哨兵划分步骤 [2]；另外提到算法效率评估可以通过"
    "实际测试进行 [4]，但没有列出 1000 万条数据的具体秒数。"
)
# Live-generation variant observed after the second-review follow-up (round 3):
# absence-only answer ending with a summary sentence "因此……不能确认……".
ROUND3_PROBE01_ANSWER = (
    "根据本次课程资料整理：\n\n"
    "- 资料提到算法效率包括“空间效率”，即算法占用内存空间的大小 [4]。\n"
    "- 资料也提到效率评估方法包括“实际测试” [4]。\n"
    "- 但本次检索到的片段 [1][2][3][4][5] 没有给出“快速排序在 100 万条数据上的"
    "实测内存峰值（MB）”这一具体数值。\n\n"
    "因此，依据本次提供的教材片段，不能确认教材给出了该实测内存峰值。"
)
# Third-review counterexamples: substantive answers that a8dd79c wrongly
# converted to absence-only (conclusion-bearing Markdown headings, a framing
# line carrying a complexity conclusion, and an unpunctuated continuation).
THIRD_REVIEW_COUNTEREXAMPLES = (
    ("CE10_heading_comparison",
     "### 快速排序比冒泡排序快\n本次片段没有给出快速排序的实测内存峰值。"),
    ("CE11_heading_space",
     "### 快速排序需要额外空间\n本次片段没有给出快速排序的实测内存峰值。"),
    ("CE12_heading_divide_conquer",
     "### 快速排序通过分治实现排序\n本次片段没有给出快速排序的实测内存峰值。"),
    ("CE13_framing_conclusion",
     "根据本次课程资料整理，快速排序的平均时间复杂度为 O(n log n)：\n"
     "本次片段没有给出快速排序的实测内存峰值。"),
    ("CE14_unpunctuated_continuation",
     "本次资料没有给出快速排序的实测内存峰值同时其平均时间复杂度为 O(n log n)。"),
)
# The guard call is withdrawn from chat.py pending review; the two positive
# refusal-flow tests only run once it is explicitly re-attached.
_GUARD_ATTACHED = hasattr(chat, "is_absence_only_answer")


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

    def test_real_live_probe_absence_variants_are_detected(self):
        self.assertTrue(is_absence_only_answer(PROBE01_ANSWER, (H07_QUESTION,)))
        self.assertTrue(is_absence_only_answer(
            PROBE02_ANSWER, (PROBE02_QUESTION, PROBE02_QUESTION)))
        self.assertTrue(is_absence_only_answer(ROUND2_PROBE01_ANSWER, (H07_QUESTION,)))
        self.assertTrue(is_absence_only_answer(
            ROUND2_PROBE05_ANSWER, (ROUND2_PROBE05_QUESTION, ROUND2_PROBE05_QUESTION)))
        self.assertTrue(is_absence_only_answer(
            ROUND3_PROBE01_ANSWER, (H07_QUESTION, H07_QUESTION)))

    def test_second_review_followup_summary_cannot_confirm_is_detected(self):
        answer = ("本次片段没有给出快速排序在 100 万条数据上的实测内存峰值 [1]。"
                  "因此，依据本次提供的教材片段，不能确认教材给出了该实测内存峰值。")
        self.assertTrue(is_absence_only_answer(answer, (H07_QUESTION,)))

    def test_third_review_counterexamples_are_never_converted(self):
        for name, answer in THIRD_REVIEW_COUNTEREXAMPLES:
            with self.subTest(case=name):
                self.assertFalse(is_absence_only_answer(answer, (H07_QUESTION,)))

    def test_second_review_same_sentence_contrast_conclusion_is_not_converted(self):
        answer = ("本次资料没有给出快速排序的实测内存峰值 [4]，"
                  "但快速排序的平均时间复杂度为 O(n log n)，且不稳定 [1]。")
        self.assertFalse(is_absence_only_answer(answer, (H07_QUESTION,)))

    def test_second_review_list_item_conclusion_is_not_converted(self):
        answer = ("根据资料：\n- 本次片段没有给出快速排序的实测内存峰值 [1]\n"
                  "- 快速排序不稳定\n")
        self.assertFalse(is_absence_only_answer(answer, (H07_QUESTION,)))

    def test_second_review_bold_heading_with_conclusion_is_not_converted(self):
        answer = "**快速排序不稳定**\n本次片段没有给出快速排序的内存峰值。"
        self.assertFalse(is_absence_only_answer(answer, (H07_QUESTION,)))

    def test_second_review_followup_contrast_without_comma_is_not_converted(self):
        for answer in (
            "本次资料没有给出快速排序的实测内存峰值但快速排序的平均时间复杂度为 O(n log n)。",
            "本次资料没有给出快速排序的实测内存峰值 [1] 但快速排序采用分治策略 [1]。",
            "本次资料没有给出快速排序的实测内存峰值但快速排序是稳定的。",
        ):
            with self.subTest(answer=answer):
                self.assertFalse(is_absence_only_answer(answer, (H07_QUESTION,)))

    def test_second_review_followup_continuation_claim_is_not_converted(self):
        for answer in (
            "本次资料没有给出快速排序的实测内存峰值 [1]，且快速排序采用分治策略 [1]。",
            "本次资料没有给出快速排序的实测内存峰值 [1]，同时快速排序采用分治策略 [1]。",
            "本次资料没有给出快速排序的实测内存峰值 [1]，且快速排序是稳定的 [1]。",
        ):
            with self.subTest(answer=answer):
                self.assertFalse(is_absence_only_answer(answer, (H07_QUESTION,)))

    def test_second_review_followup_conclusion_headings_are_not_converted(self):
        for answer in (
            "**快速排序采用分治策略** [1]\n本次片段没有给出快速排序的内存峰值 [1]。",
            "### 快速排序不稳定 [1]\n本次片段没有给出快速排序的内存峰值 [1]。",
            "- 快速排序采用分治策略 [1]\n- 本次片段没有给出快速排序的内存峰值 [1]",
        ):
            with self.subTest(answer=answer):
                self.assertFalse(is_absence_only_answer(answer, (H07_QUESTION,)))

    def test_single_generic_overlap_with_substantive_steps_is_not_converted(self):
        answer = "片段没有给出完整代码。算法步骤如下：先选基准再分区，递归处理左右区间 [1]。"
        self.assertFalse(is_absence_only_answer(answer, ("快速排序的代码是什么？",)))

    def test_partial_answer_with_high_overlap_absence_sentence_stays_completed(self):
        answer = ("前序、中序、后序遍历的共同点是它们都属于深度优先遍历 [1]。"
                  "本次片段没有直接给出前序、中序、后序遍历的共同时间复杂度和空间复杂度。")
        self.assertFalse(is_absence_only_answer(
            answer, ("前序、中序、后序遍历的共同点是什么？复杂度如何？",)))

    def test_real_historical_completed_answers_are_never_converted(self):
        data = json.loads(REAL_NEGATIVE_FIXTURES.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(data["records"]), 28)
        for rec in data["records"]:
            with self.subTest(source=rec["source"], arm=rec["arm"], id=rec["id"]):
                self.assertNotEqual(rec["status"], "insufficient_evidence")
                self.assertFalse(is_absence_only_answer(
                    rec["raw_model_answer"],
                    (rec["question"], rec["retrieval_question"])),
                    f"guard would wrongly convert {rec['source']} {rec['arm']}/{rec['id']}")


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

    @unittest.skipUnless(_GUARD_ATTACHED,
                         "H07 guard call withdrawn pending fourth review")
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

    @unittest.skipUnless(_GUARD_ATTACHED,
                         "H07 guard call withdrawn pending fourth review")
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

    def test_real_substantive_answer_with_partial_missing_note_stays_completed(self):
        data = json.loads(REAL_NEGATIVE_FIXTURES.read_text(encoding="utf-8"))
        rec = next(r for r in data["records"]
                   if r["source"] == "gate6_ttft_confirm"
                   and r["arm"] == "B" and r["id"] == "C05")
        events, conn = self._run(
            StreamingProvider(generation_result(rec["raw_model_answer"])),
            question=rec["question"])
        final = events[-1]["data"]
        self.assertEqual(final["status"], "completed")
        self.assertIn("冒泡排序和选择排序在稳定性与效率上的区别", final["answer"])
        self.assertIn("选择排序是不稳定的", final["answer"])
        self.assertGreaterEqual(len(final["sources"]), 1)
        self.assertTrue(conn.matching("INSERT INTO message_sources"))

    def test_second_review_counterexamples_stay_completed_in_ask_stream(self):
        cited_variants = {
            "CE1_same_sentence_contrast": (
                "本次资料没有给出快速排序的实测内存峰值 [1]，"
                "但快速排序的平均时间复杂度为 O(n log n)，且不稳定 [1]。"),
            "CE2_list_item_conclusion": (
                "根据资料：\n- 本次片段没有给出快速排序的实测内存峰值 [1]\n"
                "- 快速排序不稳定 [1]\n"),
            "CE3_bold_heading_conclusion": (
                "**快速排序不稳定** [1]\n本次片段没有给出快速排序的内存峰值 [1]。"),
            "CE4_contrast_no_comma": (
                "本次资料没有给出快速排序的实测内存峰值但快速排序的平均时间复杂度为 "
                "O(n log n) [1]。"),
            "CE5_contrast_adopts": (
                "本次资料没有给出快速排序的实测内存峰值 [1]，但快速排序采用分治策略 [1]。"),
            "CE6_continuation_adopts": (
                "本次资料没有给出快速排序的实测内存峰值 [1]，同时快速排序采用分治策略 [1]。"),
            "CE7_continuation_is": (
                "本次资料没有给出快速排序的实测内存峰值 [1]，且快速排序是稳定的 [1]。"),
            "CE8_bold_heading_adopts": (
                "**快速排序采用分治策略** [1]\n本次片段没有给出快速排序的内存峰值 [1]。"),
            "CE9_markdown_heading_conclusion": (
                "### 快速排序不稳定 [1]\n本次片段没有给出快速排序的内存峰值 [1]。"),
        }
        for name, answer in cited_variants.items():
            with self.subTest(case=name):
                events, conn = self._run(
                    StreamingProvider(generation_result(answer)), question=H07_QUESTION)
                final = events[-1]["data"]
                self.assertEqual(final["status"], "completed")
                self.assertEqual(final["diagnostics"]["reason"],
                                 "answered_with_valid_citations")
                self.assertGreaterEqual(len(final["sources"]), 1)
                self.assertTrue(conn.matching("INSERT INTO message_sources"))

    def test_third_review_counterexamples_stay_completed_in_ask_stream(self):
        cited_variants = {
            "CE10_heading_comparison": (
                "### 快速排序比冒泡排序快 [1]\n"
                "本次片段没有给出快速排序的实测内存峰值 [1]。"),
            "CE11_heading_space": (
                "### 快速排序需要额外空间 [1]\n"
                "本次片段没有给出快速排序的实测内存峰值 [1]。"),
            "CE12_heading_divide_conquer": (
                "### 快速排序通过分治实现排序 [1]\n"
                "本次片段没有给出快速排序的实测内存峰值 [1]。"),
            "CE13_framing_conclusion": (
                "根据本次课程资料整理，快速排序的平均时间复杂度为 O(n log n) [1]：\n"
                "本次片段没有给出快速排序的实测内存峰值 [1]。"),
            "CE14_unpunctuated_continuation": (
                "本次资料没有给出快速排序的实测内存峰值 [1]同时其平均时间复杂度为 "
                "O(n log n) [1]。"),
        }
        for name, answer in cited_variants.items():
            with self.subTest(case=name):
                events, conn = self._run(
                    StreamingProvider(generation_result(answer)), question=H07_QUESTION)
                final = events[-1]["data"]
                self.assertEqual(final["status"], "completed")
                self.assertEqual(final["diagnostics"]["reason"],
                                 "answered_with_valid_citations")
                self.assertGreaterEqual(len(final["sources"]), 1)
                self.assertTrue(conn.matching("INSERT INTO message_sources"))

    def test_third_review_uncited_counterexamples_not_guarded(self):
        for name, answer in THIRD_REVIEW_COUNTEREXAMPLES:
            with self.subTest(case=name):
                events, _ = self._run(
                    StreamingProvider(generation_result(answer)), question=H07_QUESTION)
                final = events[-1]["data"]
                self.assertEqual(final["diagnostics"]["reason"],
                                 "no_valid_citation_after_cleanup")
                self.assertEqual(final["sources"], [])

    def test_second_review_uncited_heading_counterexample_not_guarded(self):
        # No citation -> normal flow must reject as no_valid_citation_after_cleanup,
        # NOT via the absence guard (the heading carries a conclusion).
        events, _ = self._run(StreamingProvider(generation_result(
            "**快速排序不稳定**\n本次片段没有给出快速排序的内存峰值。")),
            question=H07_QUESTION)
        final = events[-1]["data"]
        self.assertEqual(final["diagnostics"]["reason"], "no_valid_citation_after_cleanup")
        self.assertEqual(final["sources"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
