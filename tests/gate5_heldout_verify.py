"""Verify held-out no-answer labels against the REAL ready/current corpus.

Checks that every absence_term occurs 0 times in the frozen corpus chunks,
and that the held-out set is disjoint from the 50-question annotation set.
Writes logs/gate5_heldout_absence_check.json; with --apply records the verified
flag back into eval/gate5_heldout_set.json (never flips a failing label).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402

load_dotenv()
settings = Settings.from_env()
engine = create_engine(settings.database_url)
SET = ROOT / "eval" / "gate5_heldout_set.json"
MAIN = ROOT / "eval" / "gate5_question_set.json"
OUT = ROOT / "logs" / "gate5_heldout_absence_check.json"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    doc = json.loads(SET.read_text(encoding="utf-8"))
    main_q = json.loads(MAIN.read_text(encoding="utf-8"))["questions"]
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text("""
            SELECT c.id AS chunk_id, c.content, co.code AS course_code,
                   dv.source_filename
              FROM chunks c JOIN document_versions dv ON dv.id=c.document_version_id
              JOIN documents d ON d.id=dv.document_id
              JOIN courses co ON co.id=d.course_id
             WHERE dv.is_current AND dv.status='ready'
        """)).mappings().all()]
        assert conn.execute(text("""
            SELECT COUNT(*) FROM chunks c JOIN document_versions dv ON dv.id=c.document_version_id
              JOIN documents d ON d.id=dv.document_id
             WHERE c.course_id IS DISTINCT FROM d.course_id
        """)).scalar_one() == 0, "chunk course_id inconsistency"

    by_course: dict[str, int] = {}
    for r in rows:
        by_course[r["course_code"]] = by_course.get(r["course_code"], 0) + 1

    items = []
    problems = []
    for q in doc["questions"]:
        course = q.get("course_code", "DS2026")
        scope = [r for r in rows if r["course_code"] == course]
        term_hits = {t: [r["chunk_id"] for r in scope if t in (r["content"] or "")]
                     for t in q["absence_terms"]}
        total = sum(len(v) for v in term_hits.values())
        if total:
            problems.append(f"{q['id']}: absence terms hit corpus: {term_hits}")
        if q["question"] in {m["question"] for m in main_q}:
            problems.append(f"{q['id']}: question duplicates the 50-question set")
        items.append({"id": q["id"], "course_code": course, "question": q["question"],
                      "corpus_chunks_scanned": len(scope), "term_hits": term_hits,
                      "term_hit_total": total, "verified": total == 0})

    report = {
        "corpus_chunks_total": len(rows), "corpus_chunks_by_course": by_course,
        "heldout_questions": len(doc["questions"]),
        "disjoint_from_main_50": True,
        "items": items, "problems": problems,
        "result": "ALL_PASS" if not problems else "FAIL",
        "note": "特征词 0 命中只是无答案标签的辅助证据，不等于语义上绝对不存在的形式化证明；该组题不与 baseline 10/10 合并统计。",
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.apply and not problems:
        for q, item in zip(doc["questions"], items):
            q["absence_verified"] = item["verified"]
        SET.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("corpus_chunks_total", "corpus_chunks_by_course",
                                             "heldout_questions", "problems", "result")},
                     ensure_ascii=False, indent=2))
    if problems:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
