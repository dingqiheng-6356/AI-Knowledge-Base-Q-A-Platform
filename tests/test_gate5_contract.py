"""Gate 5 contract tests: annotation set + baseline integrity (no service calls).

These freeze the evaluation methodology so a later round cannot quietly
change the question set, the gold evidence or the reported denominators.
"""

from __future__ import annotations

import json
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.cli import CHUNK_COURSE_MISMATCH_SQL, sync_chunk_course_ids  # noqa: E402
from app.rag.retriever import RETRIEVAL_SQL  # noqa: E402

SET = json.loads((ROOT / "eval" / "gate5_question_set.json").read_text(encoding="utf-8"))
RESOLUTION = json.loads((ROOT / "logs" / "gate5_gold_resolution.json").read_text(encoding="utf-8"))
FROZEN = json.loads((ROOT / "logs" / "gate5_frozen_config.json").read_text(encoding="utf-8"))


def load_log(name: str):
    p = ROOT / "logs" / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


class Gate5AnnotationContract(unittest.TestCase):
    def test_50_questions_with_required_type_counts(self):
        qs = SET["questions"]
        self.assertEqual(len(qs), 50)
        self.assertEqual(Counter(q["type"] for q in qs),
                         {"基础概念": 20, "概念比较": 10, "跨章节/跨文档": 10,
                          "资料中无答案": 10})

    def test_ids_are_unique_and_stable(self):
        ids = [q["id"] for q in SET["questions"]]
        self.assertEqual(len(ids), len(set(ids)))
        for prefix, n in (("B", 20), ("C", 10), ("X", 10), ("N", 10)):
            with self.subTest(prefix=prefix):
                self.assertEqual(len([i for i in ids if i.startswith(prefix)]), n)

    def test_annotation_meta_requires_original_pdf_basis(self):
        meta = SET["meta"]
        for key in ("annotation_date", "annotator", "basis", "config_frozen",
                    "gold_resolution", "scoring_note", "no_answer_rule"):
            with self.subTest(key=key):
                self.assertTrue(meta[key])
        for q in SET["questions"]:
            with self.subTest(q=q["id"]):
                self.assertEqual(q["annotation"]["date"], meta["annotation_date"])
                src = q["annotation"]["source"]
                self.assertTrue(any(k in src for k in ("PDF", "全语料", "《Hello")),
                                f"annotation source must name the original material: {src}")

    def test_every_answerable_question_has_gold_and_points(self):
        for q in SET["questions"]:
            if not q["answerable"]:
                continue
            with self.subTest(q=q["id"]):
                self.assertTrue(q["gold_chunk_ids"], "gold chunk ids must be resolved on real DB")
                self.assertGreaterEqual(len(q["reference_points"]), 3)
                for g in q["gold_evidence"]:
                    self.assertIn("source_filename", g)
                    self.assertIsInstance(g["page"], int)
                    self.assertTrue(g["gold_chunk_ids"])
                for p in q["reference_points"]:
                    self.assertTrue(p["any_of"])

    def test_no_answer_subtypes_and_absence_verification(self):
        noans = [q for q in SET["questions"] if not q["answerable"]]
        self.assertEqual(len(noans), 10)
        self.assertEqual(Counter(q["no_answer_subtype"] for q in noans),
                         {"考试范围/老师要求类": 5, "相关概念存在但细节缺失": 5})
        for q in noans:
            with self.subTest(q=q["id"]):
                self.assertTrue(q["absence_verified"])
                self.assertTrue(q["absence_terms"])
                self.assertEqual(q["expected"]["status"], "insufficient_evidence")
                self.assertEqual(q["expected"]["sources"], [])
                self.assertEqual(q["gold_evidence"], [])

    def test_gold_resolution_passed_on_real_corpus(self):
        self.assertTrue(RESOLUTION["passed"])
        self.assertEqual(RESOLUTION["total"], 50)
        self.assertEqual(RESOLUTION["answerable"], 40)
        self.assertEqual(RESOLUTION["no_answer"], 10)
        self.assertEqual(RESOLUTION["problems"], [])
        self.assertEqual(RESOLUTION["corpus_chunks"], 402)

    def test_frozen_config_is_exactly_the_gate4_baseline(self):
        c = FROZEN["config"]
        self.assertEqual(c["prompt_version"], "grounded-v3")
        self.assertEqual(c["top_k"], 5)
        self.assertEqual(c["model"], "text-embedding-v4")
        self.assertEqual(c["dim"], 1024)
        self.assertEqual(c["generation_model"], "qwen3.8-flash")
        self.assertEqual(FROZEN["vector_dims_in_use"], [{"dim": 1024, "n": 433}])
        self.assertEqual(FROZEN["chunk_course_mismatches"], 0)
        self.assertEqual(len(FROZEN["corpus"]), 4)

    def test_retrieval_still_uses_parent_chain_and_sync_is_chunk_only(self):
        self.assertIn("d.course_id = :course_id", RETRIEVAL_SQL)
        self.assertNotIn("c.course_id = :course_id", RETRIEVAL_SQL)
        src = (ROOT / "backend/app/cli.py").read_text(encoding="utf-8")
        self.assertIn("UPDATE chunks c SET course_id = d.course_id", src)
        self.assertIn("synced += n", src)
        self.assertIn("CHUNK_COURSE_INCONSISTENT", src)
        self.assertIn("JOIN document_versions dv", CHUNK_COURSE_MISMATCH_SQL)
        self.assertTrue(callable(sync_chunk_course_ids))


class Gate5BaselineIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = load_log("gate5_baseline_results.json")
        cls.metrics = load_log("gate5_baseline_metrics.json")

    def test_all_50_real_runs_exist_and_one_conversation_each(self):
        self.assertIsNotNone(self.results)
        recs = self.results["records"]
        self.assertEqual(len(recs), 50)
        self.assertEqual(len({r["conversation_id"] for r in recs}), 50)
        self.assertEqual(len({r["client_request_id"] for r in recs}), 50)
        for r in recs:
            with self.subTest(q=r["id"]):
                self.assertEqual(r["http_status"], 200)
                self.assertIsNotNone(r["message_id"])
                self.assertEqual(len(r["top5"]), 5)
                self.assertIn(r["status"], ("completed", "insufficient_evidence"))
                self.assertEqual(r["prompt_version"], "grounded-v3")
                self.assertEqual(r["generation_model"], "qwen3.8-flash")

    def test_reported_metrics_match_raw_records(self):
        if not self.metrics:
            self.skipTest("baseline metrics not generated yet")
        recs = self.results["records"]
        ans = [r for r in recs if r["answerable"]]
        self.assertEqual(self.metrics["hit_at_5"]["denominator"], len(ans))
        self.assertEqual(self.metrics["sample_counts"]["total"], 50)
        self.assertEqual(self.metrics["sample_counts"]["citations"],
                         sum(len(r["sources"] or []) for r in recs))
        self.assertLessEqual(self.metrics["hit_at_5"]["hits"], len(ans))
        self.assertEqual(self.metrics["no_answer_refusal"]["denominator"], 10)

    def test_judge_model_differs_from_generation_model(self):
        j = load_log("gate5_judge_results.json")
        if not j:
            self.skipTest("judge results not generated yet")
        self.assertNotEqual(j["judge_model"], j["generation_model"])
        self.assertEqual(len(j["results"]), 40)
        self.assertTrue(all(v.get("ok") for v in j["results"].values()))

    def test_every_citation_confirmed_against_original_pdf(self):
        p = load_log("gate5_pdf_citation_check.json")
        if not p:
            self.skipTest("PDF citation check not generated yet")
        self.assertEqual(p["citations_checked"], 140)
        self.assertEqual(p["levels"], {"pdf_text_confirmed": 140})

    def test_manual_review_records_real_verdicts(self):
        r = load_log("gate5_manual_review.json")
        if not r:
            r = json.loads((ROOT / "eval" / "gate5_manual_review.json").read_text(encoding="utf-8"))
        self.assertEqual(len(r["citation_spot_check"]["items"]),
                         r["citation_spot_check"]["sample_size"])
        self.assertEqual(len(r["answer_correctness_review"]["items"]), 11)
        for item in r["citation_spot_check"]["items"]:
            with self.subTest(item=item["key"]):
                self.assertIn(item["verdict"], ("supported", "partial", "unsupported"))
                self.assertTrue(item["note"])


class Gate5WordingContract(unittest.TestCase):
    """GATE5 review (2026-12-26): freeze the corrected reporting wording."""

    @classmethod
    def setUpClass(cls):
        cls.metrics = load_log("gate5_baseline_metrics.json")

    def test_page_hit_at_5_is_page_interval_overlap(self):
        m = self.metrics
        self.assertEqual(m["page_hit_at_5"]["hits"], 35)
        self.assertEqual(m["page_hit_at_5"]["denominator"], 40)
        self.assertIn("page_start <= 标注物理页 <= page_end", m["page_hit_at_5"]["definition"])
        self.assertIn("页面区间重叠", m["page_hit_at_5"]["definition"])
        self.assertEqual(m["hit_at_5"]["hits"], 35)

    def test_keyword_coverage_reports_macro_and_micro_separately(self):
        c = self.metrics["reference_point_keyword_coverage"]
        self.assertIn("any_of", c["matching"])
        self.assertEqual(c["macro_mean_per_question"], 0.8979)
        self.assertEqual(c["micro_points_hit_rate"], 0.902)
        self.assertEqual((c["points_hit"], c["total_points"]), (138, 153))
        self.assertIn("非人类评审", c["matching"] + c["definition"])

    def test_second_model_and_citation_wording_keys(self):
        m = self.metrics
        self.assertIn("第二模型要点评审", m["second_model_point_review"]["note"])
        self.assertIn("非独立第三方", m["second_model_point_review"]["note"])
        self.assertEqual(m["second_model_point_review"]["model"], "qwen3.7-plus")
        self.assertEqual(m["citation_locatability"]["citations_checked"], 140)
        self.assertEqual(m["citation_locatability"]["levels"], {"pdf_text_confirmed": 140})
        s = m["citation_semantic_spot_check"]
        self.assertEqual(s["sample_size"], 24)
        self.assertEqual(s["verdicts"], {"supported": 22, "partial": 2, "unsupported": 0})
        self.assertEqual(s["not_semantically_reviewed"], 116)
        self.assertIn("in-sample", m["no_answer_refusal"]["definition"])
        self.assertIn("review flag", m["citation_auto_stratification"]["definition"])
        self.assertIn("citation_without_annotated_support", m["review_flags"])
        for stale in ("keyed_point_scoring", "independent_judge", "error_types", "citation_support"):
            with self.subTest(stale=stale):
                self.assertNotIn(stale, m)

    def test_annotator_is_ai_assisted_not_human(self):
        self.assertIn("非人类评审", SET["meta"]["annotator"])
        self.assertIn("非人类评审", SET["meta"]["scoring_note"])
        for q in SET["questions"]:
            with self.subTest(q=q["id"]):
                self.assertIn("非人类评审", q["annotation"]["by"])

    def test_heldout_set_is_new_and_verified(self):
        held = json.loads((ROOT / "eval" / "gate5_heldout_set.json").read_text(encoding="utf-8"))
        qs = held["questions"]
        self.assertEqual(len(qs), 10)
        self.assertEqual(len({q["id"] for q in qs}), 10)
        self.assertTrue(all(not q["answerable"] for q in qs))
        self.assertTrue(all(q["absence_verified"] for q in qs))
        main_questions = {q["question"] for q in SET["questions"]}
        for q in qs:
            with self.subTest(q=q["id"]):
                self.assertNotIn(q["question"], main_questions)
                self.assertEqual(q["expected"]["status"], "insufficient_evidence")
                self.assertEqual(q["expected"]["sources"], [])
        check = load_log("gate5_heldout_absence_check.json")
        self.assertEqual(check["result"], "ALL_PASS")
        self.assertEqual(check["corpus_chunks_total"], 431)
        self.assertEqual(check["corpus_chunks_by_course"], {"DS2026": 402, "DS2026_TEST": 29})


class Gate5SingleVariableContract(unittest.TestCase):
    """The TOP_K experiment must change exactly one variable."""

    def test_topk8_run_differs_only_in_top_k(self):
        p = ROOT / "logs" / "gate5_topk8_results.json"
        if not p.exists():
            self.skipTest("TOP_K=8 run not executed yet")
        d = json.loads(p.read_text(encoding="utf-8"))
        cfg = d["runtime_config"]
        frozen = FROZEN["config"]
        self.assertEqual(cfg["top_k"], 8)
        self.assertEqual(frozen["top_k"], 5)
        pairs = [("prompt_version", "prompt_version"), ("generation_model", "generation_model"),
                 ("embedding_model", "model"), ("embedding_dim", "dim"),
                 ("space_id", "space_id"), ("chunk_size", "chunk_size"),
                 ("chunk_overlap", "chunk_overlap")]
        for cfg_key, frozen_key in pairs:
            with self.subTest(key=cfg_key):
                self.assertEqual(cfg[cfg_key], frozen[frozen_key])
        self.assertTrue(d["frozen"]["source_sha256_ok"])
        self.assertTrue(d["frozen"]["corpus_ok"])
        self.assertTrue(d["frozen"]["chunk_course_consistent"])
        self.assertEqual(d["frozen"]["config"], frozen)
        if d.get("records_count") == 50:
            self.assertEqual(len(d["records"]), 50)
            self.assertEqual(len({r["conversation_id"] for r in d["records"]}), 50)
            for r in d["records"]:
                with self.subTest(q=r["id"]):
                    self.assertEqual(len(r["candidates"]), 8)
                    self.assertEqual(r["prompt_version"], "grounded-v3")
                    self.assertEqual(r["generation_model"], "qwen3.8-flash")


class Gate5TopKExperimentContract(unittest.TestCase):
    """Freeze the completed single-variable experiment and its rollback."""

    def test_comparison_is_based_on_two_full_real_rounds(self):
        c = load_log("gate5_topk_comparison.json")
        if not c:
            self.skipTest("comparison not generated yet")
        self.assertTrue(c["same_question_set"])
        self.assertEqual(c["question_count"], 50)
        self.assertEqual(c["rounds"]["topk8"]["runtime_config"]["top_k"], 8)
        rows = {r["metric"]: r for r in c["metric_rows"]}
        self.assertEqual(rows["Hit@5 (40 可回答)"]["topk5"], 35)
        self.assertEqual(rows["Hit@5 (40 可回答)"]["topk8"], 35)
        self.assertEqual(rows["页码级 Hit@5（页面区间重叠）"]["topk8"], 35)
        self.assertEqual(rows["Hit@full_k（实际候选）"]["topk8"], 39)
        self.assertEqual(rows["无答案正确拒答（in-sample）"]["topk8"], 10)
        self.assertGreater(c["latency"]["http_total_ms"]["delta_mean_ms"], 0)

    def test_round_wording_keys_are_consistent(self):
        m8 = load_log("gate5_baseline_metrics_topk8.json")
        if not m8:
            self.skipTest("TOP_K=8 metrics not generated yet")
        for key in ("reference_point_keyword_coverage", "second_model_point_review",
                    "citation_locatability", "citation_semantic_spot_check",
                    "review_flags", "error_labels"):
            with self.subTest(key=key):
                self.assertIn(key, m8)
        self.assertEqual(m8["citation_locatability"]["citations_checked"], 192)
        self.assertEqual(m8["citation_semantic_spot_check"]["not_semantically_reviewed"], 168)
        self.assertEqual(m8["second_model_point_review"]["model"], "qwen3.7-plus")

    def test_token_usage_is_real_and_increases(self):
        t = load_log("gate5_topk_token_usage.json")
        if not t:
            self.skipTest("token usage not computed yet")
        self.assertEqual(t["rounds"]["topk5"]["missing_usage_ids"], [])
        self.assertEqual(t["rounds"]["topk8"]["missing_usage_ids"], [])
        self.assertEqual(t["rounds"]["topk5"]["total_tokens"]["n"], 50)
        self.assertEqual(t["rounds"]["topk8"]["total_tokens"]["n"], 50)
        self.assertGreater(t["delta"]["total_tokens"]["mean"], 0)

    def test_heldout_ran_on_both_configs_and_final_is_topk5(self):
        for name in ("gate5_heldout_score.json", "gate5_heldout_score_topk5.json"):
            with self.subTest(name=name):
                s = load_log(name)
                if not s:
                    self.skipTest(f"{name} not generated yet")
                self.assertEqual(s["questions"], 10)
                self.assertEqual(s["total_sources"], 0)
                self.assertEqual(s["non_refusal_ids"], [])
        final = load_log("gate5_heldout_score_topk5.json")
        if final:
            self.assertEqual(final["runtime_config"]["top_k"], 5)
        probe = load_log("gate5_final_config_probe.json")
        if probe:
            self.assertEqual(probe["runtime_config"]["top_k"], 5)
            self.assertEqual(len(probe["records"][0]["candidates"]), 5)
            self.assertTrue(probe["frozen"]["source_sha256_ok"])
        # The retained runtime value must be the frozen baseline value.
        self.assertEqual(FROZEN["config"]["top_k"], 5)


if __name__ == "__main__":
    unittest.main()
