"""Resolve the 50-question annotation set against the REAL corpus (no mocks).

For every annotated gold phrase this script finds the real ready/current chunks
whose content contains the phrase, verifies the annotated PDF physical page,
and writes the resolved chunk ids back into eval/gate5_question_set.json.

For every no-answer question it verifies that each distinctive absence term
appears in ZERO chunks of the frozen DS2026 corpus, so the '资料中无答案' label
is grounded in the actual material rather than in the system's answers.

Output: logs/gate5_gold_resolution.json (evidence), updated question set.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402

load_dotenv()
settings = Settings.from_env()
engine = create_engine(settings.database_url)
SET_PATH = ROOT / "eval" / "gate5_question_set.json"
data = json.loads(SET_PATH.read_text(encoding="utf-8"))

with engine.connect() as conn:
    corpus = [dict(r) for r in conn.execute(text("""
        SELECT c.id AS chunk_id, c.page_start, c.page_end, c.content,
               dv.source_filename, dv.id AS version_id
          FROM chunks c
          JOIN document_versions dv ON dv.id=c.document_version_id
          JOIN documents d ON d.id=dv.document_id
         WHERE d.course_id=(SELECT id FROM courses WHERE code='DS2026')
           AND dv.is_current AND dv.status='ready'
           AND dv.embedding_space_id=:sid
         ORDER BY c.id
    """), {"sid": settings.space_id}).mappings().all()]

print(f"frozen corpus: {len(corpus)} chunks, space_id={settings.space_id}")
report: dict = {"corpus_chunks": len(corpus), "questions": [], "problems": []}

for q in data["questions"]:
    item = {"id": q["id"], "type": q["type"], "answerable": q["answerable"]}
    all_gold: list[int] = []
    for g in q.get("gold_evidence", []):
        hits = [c for c in corpus if g["phrase"] in c["content"]]
        ids = sorted({c["chunk_id"] for c in hits})
        g["gold_chunk_ids"] = ids
        g["resolved_pages"] = sorted({c["page_start"] for c in hits})
        g["resolved_source_filenames"] = sorted({c["source_filename"] for c in hits})
        item.setdefault("gold", []).append({
            "phrase": g["phrase"], "annotated_page": g["page"],
            "source_filename": g["source_filename"], "chunk_ids": ids,
            "resolved_pages": g["resolved_pages"],
        })
        if not ids:
            report["problems"].append(f"{q['id']}: gold phrase not found: {g['phrase']}")
        if g["source_filename"] not in g["resolved_source_filenames"]:
            report["problems"].append(f"{q['id']}: source filename mismatch for {g['phrase']}")
        # page annotation is a human reading of the PDF; allow adjacent pages for chunks spanning pages
        if ids and g["page"] not in [p for c in hits for p in (c["page_start"], c["page_end"])]:
            report["problems"].append(f"{q['id']}: annotated page {g['page']} not in chunk pages for {g['phrase']}")
        all_gold += ids
    q["gold_chunk_ids"] = sorted(set(all_gold))
    if q["answerable"] and not all_gold:
        report["problems"].append(f"{q['id']}: answerable question has no resolved gold chunk")
    if q["answerable"] and len(q.get("reference_points", [])) < 3:
        report["problems"].append(f"{q['id']}: fewer than 3 reference points")

    if not q["answerable"]:
        counts = {t: sum(1 for c in corpus if t in c["content"]) for t in q["absence_terms"]}
        item["absence_term_chunk_counts"] = counts
        q["absence_verified"] = all(v == 0 for v in counts.values())
        if not q["absence_verified"]:
            report["problems"].append(f"{q['id']}: absence term present in corpus: {counts}")
        for rel in q.get("related_concept_evidence", []):
            hits = [c["chunk_id"] for c in corpus if rel["phrase"] in c["content"]]
            rel["related_chunk_ids"] = hits
            if not hits:
                report["problems"].append(f"{q['id']}: related-concept phrase not found: {rel['phrase']}")
    report["questions"].append(item)

counts = Counter(q["type"] for q in data["questions"])
report["counts"] = dict(counts)
report["total"] = len(data["questions"])
report["answerable"] = sum(1 for q in data["questions"] if q["answerable"])
report["no_answer"] = sum(1 for q in data["questions"] if not q["answerable"])
report["no_answer_subtypes"] = dict(Counter(
    q["no_answer_subtype"] for q in data["questions"] if not q["answerable"]))
report["gold_chunk_union"] = len({cid for q in data["questions"] for cid in q["gold_chunk_ids"]})
report["passed"] = not report["problems"]

SET_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
(ROOT / "logs" / "gate5_gold_resolution.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({k: report[k] for k in ("total", "counts", "answerable", "no_answer",
                                        "no_answer_subtypes", "gold_chunk_union", "passed")},
                 ensure_ascii=False, indent=2))
if report["problems"]:
    print("PROBLEMS:")
    for p in report["problems"]:
        print(" -", p)
    raise SystemExit(1)
