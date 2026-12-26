"""Compare the two real GATE5 rounds (TOP_K=5 baseline vs TOP_K=8).

Only reads completed real-run evidence; does not run /chat, does not invent numbers.
Writes logs/gate5_topk_comparison.json and prints a compact delta table.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"


def load(name: str):
    p = LOGS / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def pick(m: dict, path: str):
    cur = m
    for k in path.split("."):
        if cur is None or k not in cur:
            return None
        cur = cur[k]
    return cur


def main() -> None:
    a = load("gate5_baseline_metrics.json")
    b = load("gate5_baseline_metrics_topk8.json")
    assert a and b, "both rounds must be scored before comparison"
    results_a = load("gate5_baseline_results.json")
    results_b = load("gate5_topk8_results.json")
    assert results_a and results_b and results_a.get("records_count") == 50 \
        and results_b.get("records_count") == 50, "both rounds need 50 completed real runs"

    rows = []
    for label, path, fmt in (
        ("Hit@5 (40 可回答)", "hit_at_5.hits", "int"),
        ("页码级 Hit@5（页面区间重叠）", "page_hit_at_5.hits", "int"),
        ("Hit@full_k（实际候选）", "hit_at_full_k.hits", "int"),
        ("参考要点关键词覆盖率 逐题均值", "reference_point_keyword_coverage.macro_mean_per_question", "pct"),
        ("参考要点关键词覆盖率 微平均", "reference_point_keyword_coverage.micro_points_hit_rate", "pct"),
        ("参考要点命中数", "reference_point_keyword_coverage.points_hit", "int"),
        ("要点全覆盖题数", "reference_point_keyword_coverage.fully_covered_questions", "int"),
        ("第二模型要点评审 fully_correct", "second_model_point_review.verdicts.fully_correct", "int"),
        ("第二模型要点评审 partially_correct", "second_model_point_review.verdicts.partially_correct", "int"),
        ("引用原文可定位性条数", "citation_locatability.citations_checked", "int"),
        ("引用语义抽查 supported", "citation_semantic_spot_check.verdicts.supported", "int"),
        ("引用语义抽查 partial", "citation_semantic_spot_check.verdicts.partial", "int"),
        ("引用语义抽查 unsupported", "citation_semantic_spot_check.verdicts.unsupported", "int"),
        ("无答案正确拒答（in-sample）", "no_answer_refusal.correct", "int"),
        ("retrieval_miss", "error_labels.retrieval_miss.count", "int"),
        ("incomplete_key_points", "error_labels.incomplete_key_points.count", "int"),
        ("citation_without_annotated_support (review flag)", "review_flags.citation_without_annotated_support.count", "int"),
    ):
        va, vb = pick(a, path) or 0, pick(b, path) or 0
        delta = round(vb - va, 4)
        rows.append({"metric": label, "path": path, "topk5": va, "topk8": vb,
                     "delta": delta, "format": fmt})

    latency = {}
    for stage in ("embedding_ms", "retrieval_ms", "generation_ms", "backend_total_ms", "http_total_ms"):
        sa, sb = a["latency"][stage], b["latency"][stage]
        latency[stage] = {
            "topk5": {"mean_ms": sa["mean_ms"], "p95_ms": sa["p95_ms"]},
            "topk8": {"mean_ms": sb["mean_ms"], "p95_ms": sb["p95_ms"]},
            "delta_mean_ms": round(sb["mean_ms"] - sa["mean_ms"], 2),
            "delta_p95_ms": round(sb["p95_ms"] - sa["p95_ms"], 2),
        }

    ids_a = {r["id"] for r in results_a["records"]}
    ids_b = {r["id"] for r in results_b["records"]}
    ea = load("gate5_error_analysis.json")
    eb = load("gate5_error_analysis_topk8.json")
    by_q = []
    if ea and eb:
        ma = {q["id"]: q for q in ea["per_question"]}
        mb = {q["id"]: q for q in eb["per_question"]}
        for qid in sorted(ids_a & ids_b):
            x, y = ma.get(qid), mb.get(qid)
            if not x or not y:
                continue
            by_q.append({"id": qid, "topk5": {"hit_at_5": x["hit_at_5"],
                                               "point_coverage": x["point_coverage"],
                                               "status": x["status"],
                                               "sources_count": x["sources_count"]},
                         "topk8": {"hit_at_5": y["hit_at_5"],
                                   "point_coverage": y["point_coverage"],
                                   "status": y["status"],
                                   "sources_count": y["sources_count"]}})
    changed = [q for q in by_q if q["topk5"]["hit_at_5"] != q["topk8"]["hit_at_5"]
               or q["topk5"]["point_coverage"] != q["topk8"]["point_coverage"]
               or q["topk5"]["status"] != q["topk8"]["status"]]

    heldout = load("gate5_heldout_score.json")
    report = {
        "basis": "两轮各 50 次真实 /chat；仅运行时 TOP_K 从 5 变 8，prompt/模型/embedding/chunk/资料版本源文件 SHA 均未变",
        "rounds": {"topk5": {"results": "logs/gate5_baseline_results.json",
                             "metrics": "logs/gate5_baseline_metrics.json",
                             "run_started_at": results_a["run_started_at"],
                             "run_finished_at": results_a.get("run_finished_at")},
                   "topk8": {"results": "logs/gate5_topk8_results.json",
                             "metrics": "logs/gate5_baseline_metrics_topk8.json",
                             "run_started_at": results_b["run_started_at"],
                             "run_finished_at": results_b.get("run_finished_at"),
                             "runtime_config": results_b.get("runtime_config")}},
        "same_question_set": ids_a == ids_b,
        "question_count": len(ids_a),
        "metric_rows": rows, "latency": latency,
        "per_question": by_q, "per_question_changed_count": len(changed),
        "per_question_changed_ids": [q["id"] for q in changed],
        "heldout": heldout,
        "note": "所有数字只来自真实运行与真实落库；引用语义支持度只对分层抽查样本成立；无答案结果为 in-sample 基线，不代表泛化拒答率。",
    }
    (LOGS / "gate5_topk_comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in rows:
        print(f"{r['metric']:<48} 5->{r['topk5']}  8->{r['topk8']}  delta={r['delta']}")
    print("--- latency mean/p95 (ms) ---")
    for k, v in latency.items():
        print(f"{k:<20} mean {v['topk5']['mean_ms']}->{v['topk8']['mean_ms']} "
              f"p95 {v['topk5']['p95_ms']}->{v['topk8']['p95_ms']}")
    print("changed questions:", report["per_question_changed_ids"])


if __name__ == "__main__":
    main()
