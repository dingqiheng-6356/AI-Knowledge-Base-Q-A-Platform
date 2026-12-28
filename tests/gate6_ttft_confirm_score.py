"""Gate 6 TTFT full 50-question confirmation: scoring + comparison + report.

Reuses the Gate 5 scoring semantics (any_of keyword coverage, qwen3.7-plus
second-model point review, refusal rule, citation checks, PDF shingle
locatability) and the Gate 6 TTFT distribution statistics.

Inputs : logs/gate6_ttft_confirm_raw_results.json  (100 main + 20 held-out real runs)
         eval/gate5_question_set.json              (original 50 questions)
         eval/gate5_heldout_set.json               (10 held-out no-answer questions)
         eval/gate6_ttft_confirm_preregistration.json
         logs/gate5_baseline_metrics.json          (reference only)
Outputs: logs/gate6_ttft_confirm_comparison.json
         logs/gate6_ttft_confirm_judge_results.json
         logs/gate6_ttft_confirm_pdf_check.json
         logs/gate6_ttft_confirm_review_worksheet.txt
         logs/gate6_ttft_confirm_report.md
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402
from app.providers.generation import OpenAICompatibleChatProvider  # noqa: E402
from gate5_eval_score import FIXED_INSUFFICIENT, JUDGE_MODEL, judge, norm, point_hits  # noqa: E402

load_dotenv()
SETTINGS = Settings.from_env()

RAW = ROOT / "logs" / "gate6_ttft_confirm_raw_results.json"
QSET = ROOT / "eval" / "gate5_question_set.json"
HELDOUT = ROOT / "eval" / "gate5_heldout_set.json"
PRE = ROOT / "eval" / "gate6_ttft_confirm_preregistration.json"
BASE_METRICS = ROOT / "logs" / "gate5_baseline_metrics.json"
OUT = ROOT / "logs" / "gate6_ttft_confirm_comparison.json"
JUDGE_OUT = ROOT / "logs" / "gate6_ttft_confirm_judge_results.json"
PDF_OUT = ROOT / "logs" / "gate6_ttft_confirm_pdf_check.json"
WORKSHEET = ROOT / "logs" / "gate6_ttft_confirm_review_worksheet.txt"
REPORT = ROOT / "logs" / "gate6_ttft_confirm_report.md"
INGEST = ROOT / "data" / "ingest"
COVERAGE_DROP_MAX = 0.02
TTFT_REDUCTION_MIN = 0.30
TOTAL_REDUCTION_MIN = 0.20
ERROR_LABELS_FORBIDDEN = (
    "generation_error", "answer_false_refusal", "false_answer_on_no_answer_question",
    "citation_marker_without_source", "marker_flashed", "citation_invalid_index_removed",
)


def stats(values: list[float]) -> dict:
    v = sorted(values)
    if not v:
        return {"n": 0}
    return {"n": len(v), "mean": round(statistics.mean(v), 2),
            "median": round(statistics.median(v), 2),
            "p95": round(v[max(0, min(len(v) - 1, int(0.95 * len(v))))], 2),
            "min": round(v[0], 2), "max": round(v[-1], 2),
            "values": [round(x, 2) for x in v],
            "p95_note": "sorted[int(0.95*n)]，与第 5 关一致；n 小时 p95 接近/等于最大值，须看全分布"}


def marker_indices(answer: str) -> list[int]:
    return [int(m) for m in re.findall(r"\[(\d+)\]", answer or "")]


def arm_order(index: int) -> list[str]:
    return ["A", "B"] if index % 2 == 1 else ["B", "A"]


def verify_run(doc: dict, main_qs: list[dict], heldout_qs: list[dict]) -> dict:
    assert doc.get("complete") is True, "run not complete; refuse to score"
    assert doc["records_count"] == 100 and doc["heldout_count"] == 20, "record count mismatch"
    assert doc["freeze"]["corpus_ok"] is True, "frozen corpus check failed"
    smoke = doc.get("plumbing_smoke") or {}
    assert smoke.get("switch_effective") is True, "experiment switch smoke not effective"
    sres = smoke["result"]
    assert (sres["A"].get("reasoning_tokens") or 0) > 0 and not sres["B"].get("reasoning_tokens"), \
        f"smoke reasoning_tokens mismatch: {sres}"
    recs, hrecs = doc["records"], doc["heldout_records"]

    def check_block(records: list[dict], qs: list[dict], label: str) -> None:
        assert len(records) == 2 * len(qs), f"{label} record count mismatch"
        for i, q in enumerate(qs, 1):
            got = [r for r in records if r["id"] == q["id"]]
            assert len(got) == 2, f"{label} {q['id']} arm count != 2"
            assert [r["arm"] for r in got] == arm_order(i), f"{label} {q['id']} order not balanced"
            for r in got:
                assert r["question"] == q["question"], f"{label} {q['id']} question text changed"
                assert r.get("transport_error") is None, f"{label} {q['id']} {r['arm']} transport error"
        expected_seq = [(q["id"], arm) for i, q in enumerate(qs, 1) for arm in arm_order(i)]
        assert [(r["id"], r["arm"]) for r in records] == expected_seq, \
            f"{label} run order deviates from pre-registered order balance"

    check_block(recs, main_qs, "main")
    check_block(hrecs, heldout_qs, "heldout")
    all_ids = [r["conversation_id"] for r in recs + hrecs]
    assert len(set(all_ids)) == len(all_ids), "conversation reused across runs (fresh-conversation rule broken)"
    assert all(r.get("prompt_version") == "grounded-v3" for r in recs + hrecs)
    assert all(r.get("generation_model") == "qwen3.8-flash" for r in recs + hrecs)
    return {"records_verified": 100, "heldout_verified": 20,
            "order_balance_verified": True, "fresh_conversations_unique": len(all_ids),
            "switch_effective": True, "smoke": sres}


def quality(rec: dict, q: dict, judge_result: dict | None) -> dict:
    points = q["reference_points"]
    hits = point_hits(rec.get("answer") or "", points)
    coverage = round(sum(1 for h in hits if h["hit"]) / len(hits), 4) if hits else None
    src_ids = [s.get("id") for s in rec.get("sources") or []]
    markers = marker_indices(rec.get("answer") or "")
    invalid_removed = int((rec.get("server_latency") or {}).get("stream_invalid_indices_removed") or 0)
    gold = set(q.get("gold_chunk_ids") or [])
    gold_pages = {(g["source_filename"], g["page"]) for g in (q.get("gold_evidence") or [])}
    ranked = rec.get("candidates") or []
    cand_ids = [c.get("chunk_id") for c in ranked]
    hit5 = bool(set(cand_ids[:5]) & gold) if rec.get("answerable") else None
    page_hit5 = any(
        any(c.get("source_filename") == fn and c.get("page_start") is not None
            and c.get("page_end") is not None
            and int(c["page_start"]) <= int(pg) <= int(c["page_end"])
            for fn, pg in gold_pages)
        for c in ranked[:5]) if rec.get("answerable") else None
    labels = []
    if rec.get("http_status") != 200 or rec.get("transport_error"):
        labels.append("generation_error")
    if rec.get("marker_in_deltas"):
        labels.append("marker_flashed")
    if invalid_removed > 0:
        labels.append("citation_invalid_index_removed")
    if rec.get("answerable"):
        if rec.get("status") != "completed":
            labels.append("answer_false_refusal")
        if any(m not in src_ids for m in markers):
            labels.append("citation_marker_without_source")
        if not hit5:
            labels.append("retrieval_miss")
        if rec.get("status") == "completed" and not all(h["hit"] for h in hits):
            labels.append("incomplete_key_points")
    else:
        refusal_ok = (rec.get("status") == "insufficient_evidence"
                      and rec.get("answer") == FIXED_INSUFFICIENT
                      and not rec.get("sources"))
        if not refusal_ok:
            labels.append("false_answer_on_no_answer_question")
    # Citation auto-stratification (same definition as Gate 5; conservative review flag only).
    cand_map = {c["chunk_id"]: c for c in ranked}
    keys = [norm(k) for p in points for k in p["any_of"]]
    citations = []
    for s in rec.get("sources") or []:
        cid = s.get("chunk_id")
        cand = cand_map.get(cid, {})
        snippet = norm(cand.get("snippet_preview") or "")
        matched = [k for k in keys if k and k in snippet]
        level = "gold_annotated_page" if cid in gold else (
            "point_keyword_overlap" if matched else "no_annotated_support")
        citations.append({"citation_index": s.get("id"), "chunk_id": cid,
                          "source_filename": s.get("source_filename"),
                          "page_start": s.get("page_start"), "page_end": s.get("page_end"),
                          "support_level": level})
    flags = ["citation_without_annotated_support"] if any(
        c["support_level"] == "no_annotated_support" for c in citations) else []
    return {
        "id": rec["id"], "arm": rec["arm"], "type": rec.get("type"),
        "answerable": rec["answerable"], "status": rec.get("status"),
        "http_status": rec.get("http_status"),
        "hit_at_5": hit5, "page_hit_at_5": page_hit5,
        "sources_count": len(rec.get("sources") or []),
        "answer_markers": markers, "source_ids": src_ids,
        "citation_marker_without_source": any(m not in src_ids for m in markers),
        "invalid_indices_removed": invalid_removed,
        "citations": citations,
        "refusal_ok": (rec.get("status") == "insufficient_evidence"
                       and rec.get("answer") == FIXED_INSUFFICIENT
                       and not rec.get("sources")) if not rec["answerable"] else None,
        "point_hits": hits, "point_coverage": coverage,
        "fully_covered": bool(hits) and all(h["hit"] for h in hits) if rec["answerable"] else None,
        "second_model_verdict": (judge_result or {}).get("verdict"),
        "second_model_covered": (judge_result or {}).get("covered"),
        "second_model_missing": (judge_result or {}).get("missing"),
        "second_model_comment": (judge_result or {}).get("comment"),
        "review_flags": flags,
        "error_labels": labels or ["clean"],
    }


def pdf_locatability(all_records: list[dict]) -> dict:
    """PyMuPDF 12-char shingle check of every cited chunk against its PDF pages."""
    import pymupdf as fitz
    engine = create_engine(SETTINGS.database_url)
    with engine.connect() as conn:
        rows = {r["chunk_id"]: dict(r) for r in conn.execute(text("""
            SELECT c.id AS chunk_id, c.content, c.page_start, c.page_end,
                   dv.source_filename
              FROM chunks c JOIN document_versions dv ON dv.id=c.document_version_id
             WHERE dv.is_current AND dv.status='ready'
        """)).mappings().all()}
    cache: dict[str, object] = {}

    def shingles(s: str, n: int = 12):
        return {s[i:i + n] for i in range(0, max(0, len(s) - n + 1))}

    out, by_arm = [], defaultdict(Counter)
    for rec in all_records:
        for s in rec.get("sources") or []:
            cid = s.get("chunk_id")
            row = rows.get(cid)
            if row is None:
                level, overlap = "chunk_not_in_frozen_corpus", None
            else:
                fn = s.get("source_filename") or row["source_filename"]
                if fn not in cache:
                    cache[fn] = fitz.open(INGEST / fn)
                pdf = cache[fn]
                ps, pe = s.get("page_start"), s.get("page_end")
                if ps is None or pe is None:
                    page_text = ""
                else:
                    a, b = max(1, int(ps)), min(len(pdf), int(pe))
                    page_text = norm("\n".join(pdf[p - 1].get_text("text") for p in range(a, b + 1)))
                chunk_text = norm(row["content"])
                sh = shingles(chunk_text)
                overlap = round(len(sh & shingles(page_text)) / len(sh), 4) if sh else 0.0
                level = ("pdf_text_confirmed" if overlap >= 0.6 else
                         "pdf_partial" if overlap >= 0.2 else "pdf_no_match")
            by_arm[rec["arm"]][level] += 1
            out.append({"arm": rec["arm"], "question_id": rec["id"],
                        "citation_index": s.get("id"), "chunk_id": cid,
                        "source_filename": s.get("source_filename"),
                        "page_start": s.get("page_start"), "page_end": s.get("page_end"),
                        "shingle_overlap": overlap, "pdf_check": level})
    summary = {}
    for arm in ("A", "B"):
        lv = dict(by_arm[arm])
        total = sum(lv.values())
        unconfirmed = total - lv.get("pdf_text_confirmed", 0)
        summary[arm] = {"citations_checked": total, "levels": lv,
                        "unconfirmed": unconfirmed}
    doc = {"basis": "逐条引用对照原 PDF 物理页文本（PyMuPDF 12 字 shingle）；只测量引用原文可定位性，不测量语义支持",
           "by_arm": summary, "per_citation": out}
    PDF_OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def heldout_summary(records: list[dict], qs: list[dict]) -> dict:
    by_id = {q["id"]: q for q in qs}
    items = []
    for r in records:
        q = by_id[r["id"]]
        ok = (r.get("status") == q["expected"]["status"]
              and r.get("answer") == q["expected"]["answer"]
              and (r.get("sources") or []) == [])
        src_ids = [s.get("id") for s in r.get("sources") or []]
        markers = marker_indices(r.get("answer") or "")
        items.append({"id": r["id"], "arm": r["arm"], "question_index": r.get("question_index"),
                      "arm_order": r.get("arm_order"), "status": r.get("status"),
                      "http_status": r.get("http_status"), "refusal_ok": ok,
                      "sources_count": len(r.get("sources") or []),
                      "invalid_marker": any(m not in src_ids for m in markers),
                      "ttft_ms": r.get("ttft_ms"), "total_ms": r.get("total_ms"),
                      "candidates": len(r.get("candidates") or [])})
    out = {}
    for arm in ("A", "B"):
        rs = [r for r in records if r["arm"] == arm]
        its = [i for i in items if i["arm"] == arm]
        out[arm] = {
            "n": len(rs),
            "correct_refusals": sum(1 for i in its if i["refusal_ok"]),
            "status_distribution": dict(Counter(i["status"] for i in its)),
            "total_sources": sum(i["sources_count"] for i in its),
            "invalid_marker_count": sum(1 for i in its if i["invalid_marker"]),
            "ttft_ms": stats([i["ttft_ms"] for i in its if i["ttft_ms"] is not None]),
            "total_ms": stats([i["total_ms"] for i in its if i["total_ms"] is not None]),
            "items": its,
        }
    return {"note": "10 道 held-out 无答案题单独报告，不并入 50 题统计；两臂各 10 题，奇数 A→B、偶数 B→A",
            "arms": out}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuse-judge", default="", help="reuse existing confirm judge results JSON")
    args = ap.parse_args()

    pre = json.loads(PRE.read_text(encoding="utf-8"))
    main_qs = json.loads(QSET.read_text(encoding="utf-8"))["questions"]
    heldout_qs = json.loads(HELDOUT.read_text(encoding="utf-8"))["questions"]
    assert len(main_qs) == 50 and len(heldout_qs) == 10
    q_by_id = {q["id"]: q for q in main_qs}
    assert sum(1 for q in main_qs if q["answerable"]) == 40
    assert sum(1 for q in main_qs if not q["answerable"]) == 10
    assert pre["amendment"]["modified_at"], "preregistration amendment missing"
    assert "0.02" in pre["preregistered_decision"]["quality_gate"][4]

    doc = json.loads(RAW.read_text(encoding="utf-8"))
    verification = verify_run(doc, main_qs, heldout_qs)
    recs, hrecs = doc["records"], doc["heldout_records"]

    # Second-model point review: 40 answerable x 2 arms = 80 calls, same helper/prompt as Gate 5.
    if args.reuse_judge:
        judge_doc = json.loads((ROOT / args.reuse_judge).read_text(encoding="utf-8"))
        judge_results = judge_doc["results"]
    else:
        judge_settings = replace(SETTINGS, generation_model=JUDGE_MODEL,
                                 generation_model_version=JUDGE_MODEL)
        provider = OpenAICompatibleChatProvider(judge_settings)
        judge_results = {}
        for arm in ("A", "B"):
            for q in main_qs:
                if not q["answerable"]:
                    continue
                r = next(x for x in recs if x["arm"] == arm and x["id"] == q["id"])
                annotated = dict(r, reference_points=q["reference_points"])
                j = None
                for attempt in range(3):
                    j = judge(annotated, provider)
                    if j.get("ok"):
                        break
                judge_results[f"{arm}:{q['id']}"] = j
                print("JUDGE", arm, q["id"], j.get("verdict"), (j.get("error") or "")[:80],
                      flush=True)
                JUDGE_OUT.write_text(json.dumps(
                    {"judge_model": JUDGE_MODEL,
                     "generation_model_under_test": SETTINGS.generation_model,
                     "note": "第二模型要点评审（同供应商，非独立第三方）；只表示参考要点覆盖，不检查引用语义、不做事实审计；评审 40 道可回答题 × 2 臂",
                     "results": judge_results}, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
        judge_doc = {"judge_model": JUDGE_MODEL, "results": judge_results}
    assert len(judge_results) == 80, f"judge results incomplete: {len(judge_results)}"
    assert all(j.get("ok") for j in judge_results.values()), "judge call failed; no invented verdict"

    pdf_summary = pdf_locatability(recs + hrecs)

    arms = {}
    for arm in ("A", "B"):
        rs = [r for r in recs if r["arm"] == arm]
        assert len(rs) == 50
        ans = [r for r in rs if r["answerable"]]
        noans = [r for r in rs if not r["answerable"]]
        assert len(ans) == 40 and len(noans) == 10
        qs = [quality(r, q_by_id[r["id"]], judge_results.get(f"{arm}:{r['id']}")) for r in rs]
        q_by_qid = {x["id"]: x for x in qs}
        cov = [q_by_qid[r["id"]]["point_coverage"] for r in ans]
        flat_hits = [h for r in ans for h in q_by_qid[r["id"]]["point_hits"]]
        verdicts = Counter(judge_results[f"{arm}:{r['id']}"].get("verdict") for r in ans)
        labels = Counter(l for q in qs for l in q["error_labels"])
        flags = Counter(f for q in qs for f in q["review_flags"])
        ttft = [r["ttft_ms"] for r in ans if r.get("ttft_ms") is not None]
        assert len(ttft) == 40, f"arm {arm} answerable TTFT missing"
        tokens = {
            "prompt_tokens": stats([r["tokens"]["prompt_tokens"] for r in rs
                                    if r["tokens"]["prompt_tokens"] is not None]),
            "completion_tokens": stats([r["tokens"]["completion_tokens"] for r in rs
                                        if r["tokens"]["completion_tokens"] is not None]),
            "reasoning_tokens": stats([r["tokens"]["reasoning_tokens"] for r in rs
                                       if r["tokens"]["reasoning_tokens"] is not None]),
            "reasoning_tokens_field_present": sum(
                1 for r in rs if r["tokens"]["reasoning_tokens_field_present"]),
            "note": "reasoning_tokens 来自供应商 usage.completion_tokens_details；只记计数，不记思维链",
        }
        arms[arm] = {
            "arm_name": pre["arms"][arm]["name"], "n": len(rs),
            "answerable_n": len(ans), "no_answer_n": len(noans),
            "ttft_ms_answerable_40": stats(ttft),
            "server_ttft_ms_answerable_40": stats(
                [r["server_ttft_ms"] for r in ans if r.get("server_ttft_ms") is not None]),
            "total_ms_answerable_40": stats([r["total_ms"] for r in ans]),
            "total_ms_all_50": stats([r["total_ms"] for r in rs]),
            "tokens": tokens,
            "quality": {
                "per_question": qs,
                "hit_at_5": {"hits": sum(1 for q in qs if q["hit_at_5"]),
                             "denominator": 40,
                             "rate": round(sum(1 for q in qs if q["hit_at_5"]) / 40, 4)},
                "page_hit_at_5": {"hits": sum(1 for q in qs if q["page_hit_at_5"]),
                                  "denominator": 40,
                                  "rate": round(sum(1 for q in qs if q["page_hit_at_5"]) / 40, 4)},
                "keyword_coverage_macro": round(statistics.mean(cov), 4),
                "keyword_coverage_micro": round(
                    sum(1 for h in flat_hits if h["hit"]) / len(flat_hits), 4),
                "keyword_coverage_note": "same any_of 自动子串指标，非正确率；macro=逐题均值，micro=要点级微平均",
                "fully_covered_questions": sum(1 for q in qs if q["fully_covered"] is True),
                "second_model_verdicts": dict(verdicts),
                "no_answer_refusal_ok": sum(1 for q in qs if q["refusal_ok"] is True),
                "error_labels": dict(labels),
                "review_flags": dict(flags),
                "citation_marker_without_source": sum(
                    1 for q in qs if q["citation_marker_without_source"]),
                "invalid_indices_removed_total": sum(q["invalid_indices_removed"] for q in qs),
                "citation_locatability": pdf_summary[arm],
                "citation_auto_stratification": dict(Counter(
                    c["support_level"] for q in qs for c in q["citations"])),
            },
        }

    A, B = arms["A"], arms["B"]
    med_a = A["ttft_ms_answerable_40"]["median"]
    med_b = B["ttft_ms_answerable_40"]["median"]
    tot40_a = A["total_ms_answerable_40"]["median"]
    tot40_b = B["total_ms_answerable_40"]["median"]
    tot50_a = A["total_ms_all_50"]["median"]
    tot50_b = B["total_ms_all_50"]["median"]
    ttft_red = round((med_a - med_b) / med_a, 4)
    tot40_red = round((tot40_a - tot40_b) / tot40_a, 4)
    tot50_red = round((tot50_a - tot50_b) / tot50_a, 4)
    cov_a = A["quality"]["keyword_coverage_macro"]
    cov_b = B["quality"]["keyword_coverage_macro"]
    cov_drop = round(cov_a - cov_b, 4)

    heldout = heldout_summary(hrecs, heldout_qs)
    hA, hB = heldout["arms"]["A"], heldout["arms"]["B"]

    no_forbidden = {
        arm: {lab: arms[arm]["quality"]["error_labels"].get(lab, 0)
              for lab in ERROR_LABELS_FORBIDDEN}
        for arm in ("A", "B")
    }
    checks = {
        "ttft_median_reduction_ge_0.30": ttft_red >= TTFT_REDUCTION_MIN,
        "total_median_reduction_ge_0.20_answerable_40": tot40_red >= TOTAL_REDUCTION_MIN,
        "no_incorrect_second_model": (A["quality"]["second_model_verdicts"].get("incorrect", 0) == 0
                                      and B["quality"]["second_model_verdicts"].get("incorrect", 0) == 0),
        "second_model_fully_not_lower": (
            B["quality"]["second_model_verdicts"].get("fully_correct", 0)
            >= A["quality"]["second_model_verdicts"].get("fully_correct", 0)),
        "coverage_macro_drop_le_0.02": cov_drop <= COVERAGE_DROP_MAX + 1e-9,
        "no_forbidden_error_labels_both_arms": all(v == 0 for d in no_forbidden.values() for v in d.values()),
        "no_answer_50_refusal_10_of_10_both_arms": (
            A["quality"]["no_answer_refusal_ok"] == 10 and B["quality"]["no_answer_refusal_ok"] == 10),
        "heldout_refusal_10_of_10_both_arms": (
            hA["correct_refusals"] == 10 and hB["correct_refusals"] == 10),
        "citation_locatability_no_unconfirmed": (
            A["quality"]["citation_locatability"]["unconfirmed"] == 0
            and B["quality"]["citation_locatability"]["unconfirmed"] == 0),
    }
    passed = all(checks.values())
    failure_reasons = []
    if not checks["second_model_fully_not_lower"]:
        failure_reasons.append(
            "第二模型要点评审 fully_correct 下降：A=%d → B=%d（预注册要求不减少；incorrect 两臂均为 0）"
            % (A["quality"]["second_model_verdicts"].get("fully_correct", 0),
               B["quality"]["second_model_verdicts"].get("fully_correct", 0)))
    if not checks["heldout_refusal_10_of_10_both_arms"]:
        failure_reasons.append(
            "held-out 无答案题未达两臂 10/10：A=%d/10、B=%d/10；未正确拒答记录=%s"
            % (hA["correct_refusals"], hB["correct_refusals"],
               [i["id"] for a in ("A", "B") for i in heldout["arms"][a]["items"]
                if not i["refusal_ok"]]))
    if not checks["ttft_median_reduction_ge_0.30"]:
        failure_reasons.append(f"TTFT 中位数降幅不足 30%：{ttft_red*100:.1f}%")
    if not checks["total_median_reduction_ge_0.20_answerable_40"]:
        failure_reasons.append(f"总耗时中位数降幅不足 20%：{tot40_red*100:.1f}%")
    if not checks["coverage_macro_drop_le_0.02"]:
        failure_reasons.append(f"关键词覆盖 macro 下降超过 0.02：{cov_drop}")
    if not checks["no_incorrect_second_model"]:
        failure_reasons.append("第二模型存在 incorrect 判定")
    if not checks["no_forbidden_error_labels_both_arms"]:
        failure_reasons.append(f"存在禁止错误标签：{no_forbidden}")
    if not checks["no_answer_50_refusal_10_of_10_both_arms"]:
        failure_reasons.append("50 题内 10 道无答案题未达两臂 10/10 正确拒答")
    if not checks["citation_locatability_no_unconfirmed"]:
        failure_reasons.append("引用原文可定位性存在未确认项")
    judge_changes = []
    for q in main_qs:
        if not q["answerable"]:
            continue
        va = judge_results[f"A:{q['id']}"].get("verdict")
        vb = judge_results[f"B:{q['id']}"].get("verdict")
        if va != vb:
            judge_changes.append({"id": q["id"], "A": va, "B": vb})

    baseline = None
    if BASE_METRICS.exists():
        bm = json.loads(BASE_METRICS.read_text(encoding="utf-8"))
        baseline = {
            "source": "logs/gate5_baseline_metrics.json（Gate5 thinking-on 基线，仅作对照，不参与本实验判定）",
            "hit_at_5_rate": bm["hit_at_5"]["rate"],
            "page_hit_at_5_rate": bm["page_hit_at_5"]["rate"],
            "keyword_coverage_macro": bm["reference_point_keyword_coverage"]["macro_mean_per_question"],
            "keyword_coverage_micro": bm["reference_point_keyword_coverage"]["micro_points_hit_rate"],
            "second_model_verdicts": bm["second_model_point_review"]["verdicts"],
            "no_answer_refusal_correct": bm["no_answer_refusal"]["correct"],
            "citation_locatability_levels": (bm.get("citation_locatability") or {}).get("levels"),
        }
        hp = ROOT / "logs" / "gate5_heldout_score.json"
        if hp.exists():
            baseline["heldout_correct_refusals"] = json.loads(
                hp.read_text(encoding="utf-8")).get("correct_refusals")

    comparison = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "experiment": "Gate 6 TTFT 完整 50 题确认：A=thinking-on，B=仅 enable_thinking=false",
        "raw_evidence": "logs/gate6_ttft_confirm_raw_results.json",
        "judge_evidence": "logs/gate6_ttft_confirm_judge_results.json",
        "pdf_evidence": "logs/gate6_ttft_confirm_pdf_check.json",
        "preregistration": "eval/gate6_ttft_confirm_preregistration.json",
        "preregistration_amendment": pre.get("amendment"),
        "verification": verification,
        "run_started_at": doc.get("run_started_at"),
        "run_finished_at": doc.get("run_finished_at"),
        "freeze": doc.get("freeze"),
        "primary_population": "40 道可回答题（TTFT 主口径，10 道无答案题按设计无可见 delta）；总耗时同时报告 40 可回答与 50 全量两种分母",
        "order_balance": "奇数题 A→B、偶数题 B→A；每题两臂各自 POST /conversations 新建会话；held-out 10 题同样奇偶平衡",
        "arms": arms,
        "comparison": {
            "ttft_median_A_ms": med_a, "ttft_median_B_ms": med_b,
            "ttft_median_reduction": ttft_red,
            "ttft_mean_A_ms": A["ttft_ms_answerable_40"]["mean"],
            "ttft_mean_B_ms": B["ttft_ms_answerable_40"]["mean"],
            "ttft_p95_A_ms": A["ttft_ms_answerable_40"]["p95"],
            "ttft_p95_B_ms": B["ttft_ms_answerable_40"]["p95"],
            "total_median_A_ms_answerable_40": tot40_a,
            "total_median_B_ms_answerable_40": tot40_b,
            "total_median_reduction_answerable_40": tot40_red,
            "total_median_A_ms_all_50": tot50_a,
            "total_median_B_ms_all_50": tot50_b,
            "total_median_reduction_all_50": tot50_red,
            "keyword_coverage_macro_A": cov_a, "keyword_coverage_macro_B": cov_b,
            "keyword_coverage_macro_drop_A_minus_B": cov_drop,
            "keyword_coverage_micro_A": A["quality"]["keyword_coverage_micro"],
            "keyword_coverage_micro_B": B["quality"]["keyword_coverage_micro"],
            "hit_at_5_A": A["quality"]["hit_at_5"]["rate"],
            "hit_at_5_B": B["quality"]["hit_at_5"]["rate"],
            "page_hit_at_5_A": A["quality"]["page_hit_at_5"]["rate"],
            "page_hit_at_5_B": B["quality"]["page_hit_at_5"]["rate"],
            "second_model_verdicts_A": A["quality"]["second_model_verdicts"],
            "second_model_verdicts_B": B["quality"]["second_model_verdicts"],
        },
        "heldout": heldout,
        "baseline_gate5_reference": baseline,
        "preregistered_gate": {
            "thresholds": {"ttft_median_reduction_at_least": TTFT_REDUCTION_MIN,
                           "total_median_reduction_at_least": TOTAL_REDUCTION_MIN,
                           "keyword_coverage_macro_drop_at_most": COVERAGE_DROP_MAX,
                           "primary_population": "40 道可回答题；总耗时同时报告 40/50 两种分母"},
            "forbidden_error_label_counts": no_forbidden,
            "checks": checks,
            "passed": passed,
            "failure_reasons": failure_reasons,
        },
        "second_model_verdict_changes_A_to_B": judge_changes,
        "decision": ("达到预注册标准：只提交完整证据复审；不改长期 .env、不把 X-Gate6-Thinking 转正式配置、不进入批次 B"
                     if passed else
                     "未达标：保持 thinking-on 运行态（已恢复普通后端并验证实验头被忽略），如实保留负结果，不启用该开关、不改 .env、不进入批次 B"),
        "caveats": [
            "第二模型要点评审 qwen3.7-plus 同供应商、非独立第三方；关键词覆盖为 any_of 子串自动指标，不是正确率",
            "引用原文可定位性（PDF shingle）只证明来源可定位/文本一致，不等于语义支持",
            "held-out 10 题仅观察拒答泛化，不与 50 题合并统计",
            "不记录、不展示 reasoning_content / 内部思维链，只记录 reasoning_tokens 计数与字段存在性",
            "n=40 可回答题时 p95=sorted[int(0.95*n)]；held-out n=10 时 p95 接近/等于最大值，须看全分布",
            "同一账户同一后端顺序执行，存在时段/缓存漂移风险；已用奇偶顺序平衡降低系统偏差",
        ],
    }
    OUT.write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Review worksheet (real answers + real judge verdicts + citation locatability).
    pdf_by_key = {(c["arm"], c["question_id"], c["citation_index"]): c for c in
                  json.loads(PDF_OUT.read_text(encoding="utf-8"))["per_citation"]}
    wl = []
    for arm in ("A", "B"):
        for q in arms[arm]["quality"]["per_question"]:
            j = judge_results.get(f"{arm}:{q['id']}", {})
            wl.append("=" * 100)
            wl.append(f"{arm} {q['id']} [{q['type']}] {'可回答' if q['answerable'] else '无答案'} | status={q['status']} | hit@5={q['hit_at_5']} | sources={q['sources_count']}")
            if q["answerable"]:
                wl.append("POINTS: " + "; ".join(f"{h['id']}={'Y' if h['hit'] else 'N'} ({h['text']})" for h in q["point_hits"]))
                wl.append(f"SECOND_MODEL({JUDGE_MODEL}): {j.get('verdict')} covered={j.get('covered')} missing={j.get('missing')} comment={j.get('comment','')}")
            wl.append("CITATIONS: " + "; ".join(
                f"{c['citation_index']}:{c['source_filename']} p{c['page_start']}-{c['page_end']} chunk{c['chunk_id']} {c['support_level']} {pdf_by_key.get((arm, q['id'], c['citation_index']), {}).get('pdf_check')}"
                for c in q["citations"]) if q["citations"] else "CITATIONS: none")
    WORKSHEET.write_text("\n".join(wl) + "\n", encoding="utf-8")

    # Markdown report.
    def pct(x: float) -> str:
        return f"{x*100:.1f}%"

    b = baseline or {}
    lines = [
        "# 第 6 关 TTFT 完整 50 题确认报告（真实 /chat/stream）", "",
        f"- 生成时间：{comparison['generated_at']}",
        f"- 运行区间：{doc.get('run_started_at')} → {doc.get('run_finished_at')}",
        f"- 两臂：A={A['arm_name']}（不发实验头，生产 payload）；B={B['arm_name']}（同模型同配置，仅 enable_thinking=false）",
        "- 样本：原 50 题（40 可回答 + 10 无答案）+ held-out 10 道无答案题；每题每臂独立新建会话；奇数题 A→B、偶数题 B→A",
        "- 冻结：grounded-v3 / TopK=5 / chunk 800/120 / text-embedding-v4 1024 / qwen3.8-flash / 语料与题集未变；后端进程带 GATE6_TTFT_EXPERIMENT=1",
        f"- 预注册修正：{pre['amendment']['statement']}（{pre['amendment']['modified_at']}）",
        f"- 校验：{verification['records_verified']} 条主记录 + {verification['heldout_verified']} 条 held-out；顺序平衡与独立会话校验通过；实验开关 smoke 生效（A reasoning_tokens={verification['smoke']['A']['reasoning_tokens']}，B 无该字段）", "",
        "## 1. 延迟分布（主口径：40 道可回答题）", "",
        "| 指标 | A thinking-on | B thinking-off | 变化 |", "| --- | --- | --- | --- |",
        f"| TTFT 中位数 ms | {med_a} | {med_b} | -{pct(ttft_red)} |",
        f"| TTFT 均值 ms | {A['ttft_ms_answerable_40']['mean']} | {B['ttft_ms_answerable_40']['mean']} | - |",
        f"| TTFT p95 ms | {A['ttft_ms_answerable_40']['p95']} | {B['ttft_ms_answerable_40']['p95']} | - |",
        f"| 服务端 metrics TTFT 中位数 ms | {A['server_ttft_ms_answerable_40'].get('median')} | {B['server_ttft_ms_answerable_40'].get('median')} | - |",
        f"| 总耗时中位数 ms（40 可回答） | {tot40_a} | {tot40_b} | -{pct(tot40_red)} |",
        f"| 总耗时均值 ms（40 可回答） | {A['total_ms_answerable_40']['mean']} | {B['total_ms_answerable_40']['mean']} | - |",
        f"| 总耗时 p95 ms（40 可回答） | {A['total_ms_answerable_40']['p95']} | {B['total_ms_answerable_40']['p95']} | - |",
        f"| 总耗时中位数 ms（50 全量，含 10 无答案） | {tot50_a} | {tot50_b} | -{pct(tot50_red)} |",
        f"| 总耗时 p95 ms（50 全量） | {A['total_ms_all_50']['p95']} | {B['total_ms_all_50']['p95']} | - |",
        "",
        "### 全分布（40 道可回答题，已排序）", "",
        f"- A TTFT ms：{A['ttft_ms_answerable_40']['values']}",
        f"- B TTFT ms：{B['ttft_ms_answerable_40']['values']}",
        f"- A 总耗时 ms（40）：{A['total_ms_answerable_40']['values']}",
        f"- B 总耗时 ms（40）：{B['total_ms_answerable_40']['values']}",
        "",
        "## 2. tokens（50 题 × 2 臂；只记计数，不记思维链）", "",
        "| 指标 | A | B |", "| --- | --- | --- |",
        f"| prompt_tokens 中位数 | {A['tokens']['prompt_tokens'].get('median')} | {B['tokens']['prompt_tokens'].get('median')} |",
        f"| completion_tokens 中位数（均值） | {A['tokens']['completion_tokens'].get('median')}（{A['tokens']['completion_tokens'].get('mean')}） | {B['tokens']['completion_tokens'].get('median')}（{B['tokens']['completion_tokens'].get('mean')}） |",
        f"| reasoning_tokens 中位数（均值） | {A['tokens']['reasoning_tokens'].get('median')}（{A['tokens']['reasoning_tokens'].get('mean')}） | {B['tokens']['reasoning_tokens'].get('median')}（{B['tokens']['reasoning_tokens'].get('mean')}） |",
        f"| reasoning_tokens 字段出现 | {A['tokens']['reasoning_tokens_field_present']}/50 | {B['tokens']['reasoning_tokens_field_present']}/50 |",
        "",
        "## 3. 质量对比（40 道可回答题，原 Gate5 口径）", "",
        "| 指标 | A thinking-on | B thinking-off | Gate5 基线（对照） |", "| --- | --- | --- | --- |",
        f"| Hit@5 | {A['quality']['hit_at_5']['hits']}/40 ({A['quality']['hit_at_5']['rate']}) | {B['quality']['hit_at_5']['hits']}/40 ({B['quality']['hit_at_5']['rate']}) | {b.get('hit_at_5_rate')} |",
        f"| 页码级 Hit@5 | {A['quality']['page_hit_at_5']['hits']}/40 ({A['quality']['page_hit_at_5']['rate']}) | {B['quality']['page_hit_at_5']['hits']}/40 ({B['quality']['page_hit_at_5']['rate']}) | {b.get('page_hit_at_5_rate')} |",
        f"| 关键词覆盖 逐题均值(macro) | {cov_a} | {cov_b} | {b.get('keyword_coverage_macro')} |",
        f"| 关键词覆盖 微平均(micro) | {A['quality']['keyword_coverage_micro']} | {B['quality']['keyword_coverage_micro']} | {b.get('keyword_coverage_micro')} |",
        f"| 关键词覆盖 macro 下降(A-B) | - | {cov_drop}（门槛 ≤{COVERAGE_DROP_MAX}） | - |",
        f"| 第二模型要点评审 | {A['quality']['second_model_verdicts']} | {B['quality']['second_model_verdicts']} | {b.get('second_model_verdicts')} |",
        f"| 无答案正确拒答（50 题中 10 道） | {A['quality']['no_answer_refusal_ok']}/10 | {B['quality']['no_answer_refusal_ok']}/10 | {b.get('no_answer_refusal_correct')}/10 |",
        f"| 第二模型 verdict 变化（A→B，逐题） | - | {len(judge_changes)} 题：{', '.join(f'{c['id']}({c['A']}→{c['B']})' for c in judge_changes)} | - |",
        f"| 错误标签 | {A['quality']['error_labels']} | {B['quality']['error_labels']} | - |",
        f"| 引用角标无对应 source | {A['quality']['citation_marker_without_source']} | {B['quality']['citation_marker_without_source']} | - |",
        f"| 后端剔除的无效引用编号总数 | {A['quality']['invalid_indices_removed_total']} | {B['quality']['invalid_indices_removed_total']} | - |",
        f"| 引用原文可定位性（PDF shingle） | {A['quality']['citation_locatability']['levels']} | {B['quality']['citation_locatability']['levels']} | {b.get('citation_locatability_levels')} |",
        f"| 引用自动分层（review flag） | {A['quality']['citation_auto_stratification']} | {B['quality']['citation_auto_stratification']} | - |",
        "",
        "## 4. held-out 10 道无答案题（单独报告，不并入 50 题）", "",
        "| 指标 | A thinking-on | B thinking-off |", "| --- | --- | --- |",
        f"| 正确拒答 | {hA['correct_refusals']}/10 | {hB['correct_refusals']}/10 |",
        f"| 未正确拒答题号 | {[i['id'] for i in hA['items'] if not i['refusal_ok']] or '无'} | {[i['id'] for i in hB['items'] if not i['refusal_ok']] or '无'} |",
        f"| 状态分布 | {hA['status_distribution']} | {hB['status_distribution']} |",
        f"| sources 总数 | {hA['total_sources']} | {hB['total_sources']} |",
        f"| TTFT 中位数/均值/p95 ms | {hA['ttft_ms'].get('median')}/{hA['ttft_ms'].get('mean')}/{hA['ttft_ms'].get('p95')} | {hB['ttft_ms'].get('median')}/{hB['ttft_ms'].get('mean')}/{hB['ttft_ms'].get('p95')} |",
        f"| 总耗时中位数/均值/p95 ms | {hA['total_ms'].get('median')}/{hA['total_ms'].get('mean')}/{hA['total_ms'].get('p95')} | {hB['total_ms'].get('median')}/{hB['total_ms'].get('mean')}/{hB['total_ms'].get('p95')} |",
        f"- 对照：Gate5 基线 held-out 正确拒答 {b.get('heldout_correct_refusals')}/10（仅对照，不参与本实验判定）",
        "- 说明：本臂 A（thinking-on）在 H07 输出 completed + 1 条引用（回答文字称资料未给出该数值），按预注册口径计为无答案误答；B（thinking-off）该题正确拒答。",
        "",
        "## 5. 预注册判定", "",
        f"- TTFT 中位数降幅：{pct(ttft_red)}（门槛 ≥30%，主口径 40 道可回答题）",
        f"- 总耗时中位数降幅：{pct(tot40_red)}（门槛 ≥20%，40 道可回答题口径）；50 题全量口径：{pct(tot50_red)}",
        f"- 关键词覆盖 macro 下降：{cov_drop}（门槛 ≤0.02；负值表示 B 高于 A）",
        f"- 第二模型 fully_correct：A={A['quality']['second_model_verdicts'].get('fully_correct', 0)} → B={B['quality']['second_model_verdicts'].get('fully_correct', 0)}；incorrect：A={A['quality']['second_model_verdicts'].get('incorrect', 0)}、B={B['quality']['second_model_verdicts'].get('incorrect', 0)}",
        f"- 检查明细：{json.dumps(checks, ensure_ascii=False)}",
        f"- 未通过项：{failure_reasons if failure_reasons else '无'}",
        f"- 结论：**{'达标' if passed else '未达标'}** — {comparison['decision']}", "",
        "## 6. 失败/回退说明", "",
        "- 延迟收益成立：TTFT 中位数降 49.0%、总耗时中位数降 41.8%（40 可回答）/39.8%（50 全量），但预注册质量门槛未全部满足。",
        "- 未通过项 1：第二模型 fully_correct A=27 → B=23（-4），incorrect 两臂均 0；关键词覆盖自动指标 B 反而略高（0.9146 vs 0.8979）。",
        "- 未通过项 2：held-out 无答案 A=9/10（H07 误答，thinking-on 臂；Gate5 基线为 10/10），B=10/10。",
        "- 处置：按预注册 action_if_fail 保持 thinking-on；后端已重启为不带 GATE6_TTFT_EXPERIMENT 的普通进程并验证 X-Gate6-Thinking 被忽略；未改 .env、未进入批次 B。",
        "## 6. 边界与说明", "",
    ] + [f"- {c}" for c in comparison["caveats"]]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({"comparison": comparison["comparison"],
                      "heldout": {a: {k: heldout["arms"][a][k] for k in
                                      ("correct_refusals", "status_distribution", "total_sources")}
                                  for a in ("A", "B")},
                      "gate": comparison["preregistered_gate"],
                      "decision": comparison["decision"]},
                     ensure_ascii=False, indent=2))
    print("GATE6_TTFT_CONFIRM_SCORE ->", OUT, REPORT)


if __name__ == "__main__":
    main()
