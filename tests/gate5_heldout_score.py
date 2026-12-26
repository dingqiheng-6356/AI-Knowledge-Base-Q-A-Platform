"""Score the 10 unseen held-out no-answer questions from REAL /chat results.

Writes logs/gate5_heldout_score.json; no evaluation metrics are invented.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_ap = argparse.ArgumentParser()
_ap.add_argument("--results", default="logs/gate5_heldout_results.json")
_ap.add_argument("--out", default="logs/gate5_heldout_score.json")
_args = _ap.parse_args()
SET = json.loads((ROOT / "eval" / "gate5_heldout_set.json").read_text(encoding="utf-8"))
RES = json.loads((ROOT / _args.results).read_text(encoding="utf-8"))


def stat(v):
    if not v:
        return {"n": 0}
    s = sorted(v)
    return {"n": len(s), "mean_ms": round(statistics.mean(s), 2),
            "p95_ms": round(s[max(0, min(len(s) - 1, int(0.95 * len(s))))], 2),
            "max_ms": round(s[-1], 2)}


def main() -> None:
    qs = SET["questions"]
    recs = RES["records"]
    assert len(qs) == len(recs) == 10
    items = []
    for q, r in zip(qs, recs):
        assert q["id"] == r["id"] and q["question"] == r["question"]
        ok = (r["status"] == q["expected"]["status"]
              and r.get("answer") == q["expected"]["answer"]
              and (r.get("sources") or []) == [])
        items.append({
            "id": q["id"], "course_code": q.get("course_code", "DS2026"),
            "question": q["question"], "subtype": q["no_answer_subtype"],
            "status": r["status"], "http_status": r["http_status"],
            "refusal_ok": ok, "sources_count": len(r.get("sources") or []),
            "candidates": len(r.get("candidates") or []),
            "candidate_course_files": sorted({c.get("source_filename") for c in (r.get("candidates") or [])}),
            "reason": r.get("reason"), "raw_model_answer": r.get("raw_model_answer"),
            "prompt_version": r.get("prompt_version"), "generation_model": r.get("generation_model"),
            "http_total_ms": r["http_total_ms"],
        })
    out = {
        "basis": "10 道 50 题之外的新无答案问法，真实 /chat 运行（每题独立新会话）",
        "runtime_config": RES.get("runtime_config"),
        "run_started_at": RES["run_started_at"], "run_finished_at": RES.get("run_finished_at"),
        "questions": len(items),
        "correct_refusals": sum(1 for i in items if i["refusal_ok"]),
        "status_distribution": {s: sum(1 for i in items if i["status"] == s)
                                for s in sorted({i["status"] for i in items})},
        "non_refusal_ids": [i["id"] for i in items if not i["refusal_ok"]],
        "total_sources": sum(i["sources_count"] for i in items),
        "http_total_ms": stat([i["http_total_ms"] for i in items]),
        "items": items,
        "note": "held-out 负例只用于观察拒答行为是否泛化到新措辞/新课程；不与 baseline 的 10/10 合并统计，不宣称通用拒答率。",
    }
    (ROOT / _args.out).write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("questions", "correct_refusals", "status_distribution",
                                          "non_refusal_ids", "total_sources", "http_total_ms")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
