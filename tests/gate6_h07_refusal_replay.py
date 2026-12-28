"""Read-only replay of historical real answers against the H07 refusal guard.

Replays every completed record's real generation text (``raw_model_answer``,
falling back to sanitised ``answer`` when raw is absent, e.g. the pilot file)
from the historical evaluation result files through
``app.rag.refusal.is_absence_only_answer`` and reports which records the guard
would convert to a fixed refusal.

Expected behaviour: zero false positives on answerable records; the only
answerable hit must be the known H07 arm A defect record (held-out, not
answerable). Writes ``logs/gate6_h07_refusal_replay.json``.

Usage (no network, no DB writes, no model calls):
    PYTHONPATH=backend python tests/gate6_h07_refusal_replay.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.rag.refusal import is_absence_only_answer  # noqa: E402

SOURCES = [
    ("gate6_ttft_confirm", "logs/gate6_ttft_confirm_raw_results.json", ("records", "heldout_records")),
    ("gate5_baseline", "logs/gate5_baseline_results.json", ("records",)),
    ("gate5_topk8", "logs/gate5_topk8_results.json", ("records",)),
    ("gate6_ttft_pilot", "logs/gate6_ttft_raw_results.json", ("records",)),
]


def replay() -> dict:
    report = {"sources": {}, "unexpected_hits": [], "expected_hits": [],
              "total_completed": 0, "total_hits": 0}
    for name, rel, keys in SOURCES:
        path = ROOT / rel
        if not path.exists():
            report["sources"][name] = {"path": rel, "available": False}
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        recs = []
        for key in keys:
            recs.extend(data.get(key) or [])
        completed = [r for r in recs if r.get("status") == "completed"]
        hits = []
        for r in completed:
            raw = r.get("raw_model_answer") or r.get("answer") or ""
            if not raw:
                continue
            q = r.get("question") or ""
            rq = r.get("retrieval_question") or ""
            if is_absence_only_answer(raw, (q, rq)):
                hit = {"id": r.get("id"), "arm": r.get("arm"), "answerable": r.get("answerable"),
                       "type": r.get("type"), "question": q, "text_source":
                       "raw_model_answer" if r.get("raw_model_answer") else "answer"}
                hits.append(hit)
                is_expected = (r.get("id") == "H07" and r.get("arm") == "A"
                               and r.get("answerable") is False)
                (report["expected_hits"] if is_expected else report["unexpected_hits"]).append(
                    {**hit, "source": name})
        report["sources"][name] = {
            "path": rel, "available": True,
            "completed_records": len(completed), "hits": len(hits), "hit_ids": hits,
            "false_positives_on_answerable": sum(
                1 for h in hits if h.get("answerable") is True),
        }
        report["total_completed"] += len(completed)
        report["total_hits"] += len(hits)
    report["clean"] = not report["unexpected_hits"]
    return report


if __name__ == "__main__":
    rep = replay()
    out = ROOT / "logs" / "gate6_h07_refusal_replay.json"
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "sources"}, ensure_ascii=False, indent=2))
    for name, s in rep["sources"].items():
        print(name, "completed=", s.get("completed_records"), "hits=", s.get("hits"),
              "false_positives=", s.get("false_positives_on_answerable"))
    sys.exit(0 if rep["clean"] else 1)
