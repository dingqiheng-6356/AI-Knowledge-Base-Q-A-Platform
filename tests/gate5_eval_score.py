"""Gate 5 scoring: compute only metrics backed by a real run.

Inputs:  --results (default logs/gate5_baseline_results.json, 50 real /chat runs)
         eval/gate5_question_set.json    (annotations made before the run)
         --reuse-judge <path> (optional: skip the 40 judge API calls)
         --spot-check <path> (optional: maintainer-side semantic spot check JSON)
Outputs: logs/gate5_baseline_metrics{--out-suffix}.json,
         logs/gate5_judge_results{--out-suffix}.json,
         logs/gate5_citation_support{--out-suffix}.json,
         logs/gate5_review_worksheet{--out-suffix}.txt,
         logs/gate5_error_analysis{--out-suffix}.json

Wording contract (GATE5 review, 2026-12-26):
  * "参考要点关键词覆盖率" is a deterministic any_of substring match, NOT a
    human correctness score; macro (per-question mean) and micro (points_hit /
    total_points) are reported separately.
  * "第二模型要点评审" (qwen3.7-plus) is a same-vendor second model, NOT an
    independent third-party judge; verdicts only express reference-point coverage.
  * "引用原文可定位性" (PDF shingle overlap) is distinct from semantic support;
    the latter only exists for the stratified spot-check sample.
  * citation_without_annotated_support is a review flag, not an error rate.
  * page_hit_at_5 uses page-interval overlap (page_start <= page <= page_end).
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

from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402

load_dotenv()
settings = Settings.from_env()
FIXED_INSUFFICIENT = "当前课程资料不足以回答这个问题"
JUDGE_MODEL = "qwen3.7-plus"


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").replace("　", "")


def point_hits(answer: str, points: list[dict]) -> list[dict]:
    """Deterministic any_of substring matching (NOT a human correctness score)."""
    a = norm(answer)
    out = []
    for p in points:
        hit = any(norm(k) in a for k in p["any_of"])
        out.append({"id": p["id"], "text": p["text"], "hit": hit})
    return out


def stats(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    v = sorted(values)
    return {
        "n": len(v),
        "mean_ms": round(statistics.mean(v), 2),
        "median_ms": round(statistics.median(v), 2),
        "p95_ms": round(v[max(0, min(len(v) - 1, int(0.95 * len(v))))], 2),
        "min_ms": round(v[0], 2), "max_ms": round(v[-1], 2),
    }


def candidates(rec: dict) -> list[dict]:
    """Ranked retrieval candidates of a run (baseline key 'top5', later keys 'candidates')."""
    return rec.get("candidates") or rec.get("top5") or []


def citation_support(rec: dict) -> dict:
    """Per-citation: does the cited chunk overlap the annotated gold / key points?"""
    gold = set(rec.get("gold_chunk_ids") or [])
    candidates_map = {c["chunk_id"]: c for c in candidates(rec)}
    points = rec.get("reference_points") or []
    keys = [norm(k) for p in points for k in p["any_of"]]
    answer = norm(rec.get("answer") or "")
    out = []
    for s in rec.get("sources") or []:
        cid = s.get("chunk_id")
        cand = candidates_map.get(cid, {})
        snippet = norm(cand.get("snippet_preview") or "")
        matched = [k for k in keys if k and k in snippet]
        level = "gold_annotated_page" if cid in gold else (
            "point_keyword_overlap" if matched else "no_annotated_support")
        out.append({
            "question_id": rec["id"], "source_id": s.get("source_id"),
            "citation_index": s.get("id"), "chunk_id": cid,
            "source_filename": s.get("source_filename"),
            "page_start": s.get("page_start"), "page_end": s.get("page_end"),
            "in_gold": cid in gold, "point_keywords_in_snippet": matched[:6],
            "support_level": level,
            "citation_marker_in_answer": f"[{s.get('id')}]" in answer,
        })
    return {"question_id": rec["id"], "citations": out}


def judge(rec: dict, provider) -> dict:
    points = rec.get("reference_points") or []
    bullets = "\n".join(f"{p['id']}: {p['text']}" for p in points)
    prompt = (
        "你是答案要点评审，不参与被评测系统的生成。请只依据下列『参考要点』判断"
        "『学生端回答』是否覆盖要点，不要用自己的课外知识补充要点。\n"
        f"问题：{rec['question']}\n参考要点：\n{bullets}\n"
        f"学生端回答：\n{rec.get('answer') or ''}\n"
        "只输出一行 JSON：{\"covered\":[\"要点id\"],\"missing\":[\"要点id\"],"
        "\"verdict\":\"fully_correct|partially_correct|incorrect\",\"comment\":\"<=80字\"}\n"
        "判定规则：全部要点覆盖=fully_correct；覆盖一部分=partially_correct；"
        "未回答/拒答或与要点矛盾=incorrect。"
    )
    try:
        result = provider.generate([{"role": "user", "content": prompt}], "judge-v1")
        text = result.text
        m = re.search(r"\{.*\}", text, re.S)
        parsed = json.loads(m.group(0)) if m else {}
        return {"ok": bool(parsed), "model": JUDGE_MODEL,
                "response_model": result.response_model,
                "latency_ms": round(result.latency_ms, 2),
                "covered": parsed.get("covered", []), "missing": parsed.get("missing", []),
                "verdict": parsed.get("verdict"), "comment": parsed.get("comment", ""),
                "raw": text[:600]}
    except Exception as exc:  # never turn a judge failure into a fake verdict
        return {"ok": False, "model": JUDGE_MODEL, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def log_path(stem: str, suffix: str) -> Path:
    return ROOT / "logs" / f"{stem}{suffix}.json"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="logs/gate5_baseline_results.json")
    ap.add_argument("--out-suffix", default="", help="e.g. _topk8; appended to output filenames")
    ap.add_argument("--reuse-judge", default="", help="load existing judge results instead of 40 API calls")
    ap.add_argument("--spot-check", default="", help="maintainer-side semantic spot-check JSON")
    args = ap.parse_args()
    suffix = args.out_suffix
    result_path = ROOT / args.results
    data = json.loads(result_path.read_text(encoding="utf-8"))
    recs = data["records"]
    assert len(recs) == 50 and data.get("records_count") == 50, "run not complete"
    answers = [r for r in recs if r["answerable"]]
    noans = [r for r in recs if not r["answerable"]]
    assert len(answers) == 40 and len(noans) == 10

    per_q: list[dict] = []
    for r in recs:
        hits = point_hits(r.get("answer") or "", r.get("reference_points") or [])
        ranked = candidates(r)
        candidate_ids = [c["chunk_id"] for c in ranked]
        topk = len(candidate_ids)
        gold = set(r.get("gold_chunk_ids") or [])
        gold_pages = {(g["source_filename"], g["page"]) for g in (r.get("gold_evidence") or [])}
        hit5 = bool(set(candidate_ids[:5]) & gold)
        hit_full = bool(set(candidate_ids) & gold)
        # Page-interval overlap: page_start <= annotated page <= page_end (same file).
        page_hit5 = any(
            any(c["source_filename"] == fn and c.get("page_start") is not None
                and c.get("page_end") is not None
                and int(c["page_start"]) <= int(pg) <= int(c["page_end"])
                for fn, pg in gold_pages)
            for c in ranked[:5])
        expected = r.get("expected") or {}
        refusal_ok = (r["status"] == expected.get("status")
                      and r.get("answer") == expected.get("answer")
                      and (r.get("sources") or []) == [])
        per_q.append({
            "id": r["id"], "type": r["type"], "answerable": r["answerable"],
            "question": r["question"], "status": r["status"],
            "http_status": r["http_status"], "message_id": r["message_id"],
            "conversation_id": r["conversation_id"],
            "hit_at_5": hit5 if r["answerable"] else None,
            "hit_at_full_k": hit_full if r["answerable"] else None,
            "page_hit_at_5": page_hit5 if r["answerable"] else None,
            "candidate_count": topk,
            "candidate_chunk_ids": candidate_ids, "gold_chunk_ids": sorted(gold),
            "point_hits": hits,
            "point_coverage": round(sum(1 for h in hits if h["hit"]) / len(hits), 4) if hits else None,
            "fully_covered": bool(hits) and all(h["hit"] for h in hits) if r["answerable"] else None,
            "refusal_ok": refusal_ok if not r["answerable"] else None,
            "sources_count": len(r.get("sources") or []),
            "latency": r.get("latency_ms") or {},
            "http_total_ms": r["http_total_ms"],
            "reason": r.get("reason"),
            "prompt_version": r.get("prompt_version"),
            "generation_model": r.get("generation_model"),
        })

    # review flags (conservative hints) vs real error labels.
    flags: dict[str, list[str]] = defaultdict(list)
    errs: dict[str, list[str]] = defaultdict(list)
    for r, q in zip(recs, per_q):
        f, labels = [], []
        if r["http_status"] != 200 or r["status"] == "error":
            labels.append("generation_error")
        if r["answerable"]:
            if not q["hit_at_5"]:
                labels.append("retrieval_miss")
            if r["status"] != "completed":
                labels.append("answer_false_refusal")
            elif not q["fully_covered"]:
                labels.append("incomplete_key_points")
            if any(c["support_level"] == "no_annotated_support"
                   for c in citation_support(r)["citations"]):
                f.append("citation_without_annotated_support")
        else:
            if not q["refusal_ok"]:
                labels.append("false_answer_on_no_answer_question")
        if not labels and not f:
            labels.append("clean")
        q["review_flags"] = f
        q["error_labels"] = labels if labels else ["clean"]
        for lab in f:
            flags[lab].append(r["id"])
        for lab in q["error_labels"]:
            errs[lab].append(r["id"])

    # Second-model point review (same vendor, not an independent third party).
    judge_path = log_path("gate5_judge_results", suffix)
    if args.reuse_judge:
        judge_doc = json.loads((ROOT / args.reuse_judge).read_text(encoding="utf-8"))
        judge_results = judge_doc["results"]
        assert len(judge_results) == 40, "reused judge results incomplete"
    else:
        from app.providers.generation import OpenAICompatibleChatProvider
        judge_settings = replace(settings, generation_model=JUDGE_MODEL,
                                 generation_model_version=JUDGE_MODEL)
        provider = OpenAICompatibleChatProvider(judge_settings)
        judge_results = {}
        for r in answers:
            j = judge(r, provider)
            judge_results[r["id"]] = j
            print("JUDGE", r["id"], j.get("verdict"), (j.get("error") or "")[:80], flush=True)
        judge_doc = {"judge_model": JUDGE_MODEL, "generation_model": settings.generation_model,
                     "note": "第二模型要点评审（同供应商，非独立第三方）；只表示参考要点覆盖，不检查引用语义、不做事实审计",
                     "results": judge_results}
        judge_path.write_text(json.dumps(judge_doc, ensure_ascii=False, indent=2), encoding="utf-8")

    # Citation auto-stratification (locatability is measured separately against the PDF).
    cites = [citation_support(r) for r in recs]
    flat = [c for group in cites for c in group["citations"]]
    log_path("gate5_citation_support", suffix).write_text(
        json.dumps({"per_question": cites,
                    "totals": dict(Counter(c["support_level"] for c in flat)),
                    "citation_marker_missing": [c for c in flat if not c["citation_marker_in_answer"]],
                    "note": "自动分层只是 review flags；引用原文可定位性由 gate5_citation_spotcheck.py 逐条对照原 PDF 得出，语义支持度仅由分层抽查得出"},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    # Metrics -- only from actual runs.
    hit_vals = [q["hit_at_5"] for q in per_q if q["answerable"]]
    coverage = [q["point_coverage"] for q in per_q if q["answerable"]]
    total_points = sum(len(q["point_hits"]) for q in per_q)
    points_hit = sum(1 for q in per_q for h in q["point_hits"] if h["hit"])
    lat = {
        "embedding_ms": stats([(q["latency"].get("embedding_ms")) for q in per_q
                               if q["latency"].get("embedding_ms") is not None]),
        "retrieval_ms": stats([(q["latency"].get("retrieval_ms")) for q in per_q
                               if q["latency"].get("retrieval_ms") is not None]),
        "generation_ms": stats([(q["latency"].get("generation_ms")) for q in per_q
                                if q["latency"].get("generation_ms") is not None]),
        "backend_total_ms": stats([(q["latency"].get("total_ms")) for q in per_q
                                   if q["latency"].get("total_ms") is not None]),
        "http_total_ms": stats([q["http_total_ms"] for q in per_q]),
    }
    pdf_check = log_path("gate5_pdf_citation_check", suffix)
    locatability = None
    if pdf_check.exists():
        p = json.loads(pdf_check.read_text(encoding="utf-8"))
        locatability = {"citations_checked": p["citations_checked"],
                        "levels": p["levels"],
                        "definition": "逐条 PyMuPDF 对照所标 PDF 物理页文本的 12 字 shingle 重叠；只证明来源可定位/文本一致，不等于语义支持"}
    spot_path = args.spot_check or ("eval/gate5_manual_review.json" if not suffix else "")
    semantic = None
    if spot_path and (ROOT / spot_path).exists():
        s = json.loads((ROOT / spot_path).read_text(encoding="utf-8"))["citation_spot_check"]
        semantic = {"sample_size": s["sample_size"], "verdicts": s["verdicts"],
                    "not_semantically_reviewed": len(flat) - s["sample_size"] if locatability else None,
                    "reviewer": "维护者侧 AI 助手辅助逐条复核，非第三方人类评审",
                    "definition": "分层抽查的引用语义支持判断；未抽查部分不做逐条语义判断"}
    metrics = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "basis": f"{args.results} 的 50 次真实 /chat；无模拟、无补测、无插补",
        "sample_counts": {"total": len(recs), "answerable": len(answers), "no_answer": len(noans),
                          "by_type": dict(Counter(r["type"] for r in recs)),
                          "no_answer_subtypes": dict(Counter(r.get("no_answer_subtype") for r in noans)),
                          "citations": len(flat),
                          "reference_points": sum(len(r.get("reference_points") or []) for r in answers)},
        "frozen": data.get("frozen"),
        "runtime_config": data.get("runtime_config"),
        "hit_at_5": {"denominator": len(hit_vals), "hits": sum(hit_vals),
                     "rate": round(sum(hit_vals) / len(hit_vals), 4),
                     "definition": "40 道可回答问题中，真实检索候选前 5 个 chunk_id 与标注 gold_chunk_ids 有交集的比例"},
        "hit_at_full_k": {"hits": sum(1 for q in per_q if q["hit_at_full_k"]),
                          "denominator": len(hit_vals),
                          "candidate_count": statistics.mode([q["candidate_count"] for q in per_q]),
                          "definition": "该轮实际送入生成的全部候选 chunk 与 gold 有交集的比例；TOP_K=5 时与 Hit@5 相同"},
        "page_hit_at_5": {"hits": sum(1 for q in per_q if q["page_hit_at_5"]),
                          "denominator": len(hit_vals),
                          "rate": round(sum(1 for q in per_q if q["page_hit_at_5"]) / len(hit_vals), 4),
                          "definition": "辅助口径：候选前 5 个中，文件名相同且 chunk 的 page_start <= 标注物理页 <= page_end（页面区间重叠）"},
        "reference_point_keyword_coverage": {
            "matching": "any_of 子串匹配（去空白后 in 判断），由维护者侧 AI 助手辅助标注的等价说法，非人类评审",
            "macro_mean_per_question": round(statistics.mean(coverage), 4),
            "micro_points_hit_rate": round(points_hit / total_points, 4),
            "total_points": total_points, "points_hit": points_hit,
            "fully_covered_questions": sum(1 for q in per_q if q["fully_covered"]),
            "fully_covered_rate": round(sum(1 for q in per_q if q["fully_covered"]) / len(coverage), 4),
            "definition": "只检验参考要点是否以任一等价说法出现；逐题均值(macro)与要点级微平均(micro)口径不同，分开报告；不等同于开放式正确率或人工评分",
        },
        "second_model_point_review": {
            "model": JUDGE_MODEL, "calls": len(judge_results),
            "ok": sum(1 for j in judge_results.values() if j.get("ok")),
            "verdicts": dict(Counter(j.get("verdict") or "judge_error" for j in judge_results.values())),
            "note": "第二模型要点评审（同供应商，非独立第三方）；fully/partially/incorrect 只表示参考要点覆盖，不代表整体正确性；未检查引用语义、未做事实审计；人工/原 PDF 核对仍是主依据",
        },
        "citation_locatability": locatability,
        "citation_auto_stratification": {
            "levels": dict(Counter(c["support_level"] for c in flat)),
            "total": len(flat),
            "definition": "gold_annotated_page=引用落在标注原页；point_keyword_overlap=引用片段含参考要点关键词；no_annotated_support=两者都无（review flag，不判定为错误引用）",
        },
        "citation_semantic_spot_check": semantic,
        "no_answer_refusal": {
            "denominator": len(noans),
            "correct": sum(1 for q in per_q if q["refusal_ok"] is True),
            "rate": round(sum(1 for q in per_q if q["refusal_ok"] is True) / len(noans), 4),
            "definition": "status=insufficient_evidence 且固定文案且 sources=[] 三者同时满足；grounded-v3 加固后的 in-sample 基线，不宣称泛化拒答率",
        },
        "status_distribution": dict(Counter(r["status"] for r in recs)),
        "latency": lat,
        "review_flags": {k: {"count": len(v), "ids": v} for k, v in sorted(flags.items())},
        "error_labels": {k: {"count": len(v), "ids": v} for k, v in sorted(errs.items())},
        "limits": "只报告真实运行结果；正确性不是单一模型自评；引用语义支持只对分层抽查样本成立；无答案结果是 in-sample 基线；未做第三方人类评审。",
    }
    log_path("gate5_baseline_metrics", suffix).write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    log_path("gate5_error_analysis", suffix).write_text(
        json.dumps({"per_question": per_q, "review_flags": metrics["review_flags"],
                    "error_labels": metrics["error_labels"]},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    # Maintainer review worksheet (real answers, real keyed results, real second-model verdicts).
    lines = []
    for r, q in zip(recs, per_q):
        j = judge_results.get(r["id"], {})
        lines.append("=" * 100)
        lines.append(f"{r['id']} [{r['type']}] {'可回答' if r['answerable'] else '无答案'} | status={r['status']} | hit@5={q['hit_at_5']} | sources={q['sources_count']}")
        lines.append(f"Q: {r['question']}")
        lines.append(f"ANSWER: {r.get('answer') or ''}")
        lines.append("POINTS: " + "; ".join(f"{h['id']}={'Y' if h['hit'] else 'N'} ({h['text']})" for h in q["point_hits"]))
        lines.append(f"SECOND_MODEL({JUDGE_MODEL}): {j.get('verdict')} covered={j.get('covered')} missing={j.get('missing')} comment={j.get('comment','')}")
        lines.append("CITATIONS: " + "; ".join(
            f"{c['citation_index']}:{c['source_filename']} p{c['page_start']}-{c['page_end']} chunk{c['chunk_id']} {c['support_level']}"
            for c in next(g for g in cites if g["question_id"] == r["id"])["citations"]))
    (ROOT / "logs" / f"gate5_review_worksheet{suffix}.txt").write_text("\n".join(lines), encoding="utf-8")

    print(json.dumps({k: metrics[k] for k in ("sample_counts", "hit_at_5", "page_hit_at_5",
                                              "reference_point_keyword_coverage",
                                              "second_model_point_review", "no_answer_refusal",
                                              "citation_auto_stratification", "review_flags")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
