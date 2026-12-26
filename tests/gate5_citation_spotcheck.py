"""Gate 5: verify every cited chunk against the ORIGINAL PDF text (real files).

Uses PyMuPDF on data/ingest/<source_filename>, physical page numbers from the
real chunk rows, and 12-character shingles to measure whether the cited chunk
text is actually present on those pages. Produces a stratified review worksheet
for the maintainer-side semantic spot check.

This measures 引用原文可定位性 (text locatability), NOT semantic support.
Supports --results / --support / --out-suffix for single-variable experiment rounds.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402

load_dotenv()
settings = Settings.from_env()
engine = create_engine(settings.database_url)
INGEST = ROOT / "data" / "ingest"

ap = argparse.ArgumentParser()
ap.add_argument("--results", default="logs/gate5_baseline_results.json")
ap.add_argument("--support", default="")
ap.add_argument("--out-suffix", default="")
_args = ap.parse_args()
SUFFIX = _args.out_suffix
results = json.loads((ROOT / _args.results).read_text(encoding="utf-8"))
support = json.loads((ROOT / (_args.support or f"logs/gate5_citation_support{SUFFIX}.json")).read_text(encoding="utf-8"))


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def shingles(s: str, n: int = 12):
    return {s[i:i + n] for i in range(0, max(0, len(s) - n + 1))}


pdf_cache: dict[str, fitz.Document] = {}


def pdf_pages(filename: str, start: int | None, end: int | None) -> str:
    if filename not in pdf_cache:
        pdf_cache[filename] = fitz.open(INGEST / filename)
    doc = pdf_cache[filename]
    if start is None or end is None:
        return ""
    a, b = max(1, int(start)), min(len(doc), int(end))
    return "\n".join(doc[p - 1].get_text("text") for p in range(a, b + 1))


with engine.connect() as conn:
    chunk_rows = {r["chunk_id"]: dict(r) for r in conn.execute(text("""
        SELECT c.id AS chunk_id, c.content, c.page_start, c.page_end,
               dv.source_filename, dv.id AS version_id
          FROM chunks c JOIN document_versions dv ON dv.id=c.document_version_id
          JOIN documents d ON d.id=dv.document_id
         WHERE dv.is_current AND dv.status='ready'
    """)).mappings().all()}

out = []
for group in support["per_question"]:
    for c in group["citations"]:
        row = chunk_rows.get(c["chunk_id"])
        if row is None:
            out.append({**c, "pdf_check": "chunk_not_in_frozen_corpus"})
            continue
        page_text = norm(pdf_pages(c["source_filename"], c["page_start"], c["page_end"]))
        chunk_text = norm(row["content"])
        sh = shingles(chunk_text)
        overlap = round(len(sh & shingles(page_text)) / len(sh), 4) if sh else 0.0
        level = "pdf_text_confirmed" if overlap >= 0.6 else (
            "pdf_partial" if overlap >= 0.2 else "pdf_no_match")
        out.append({**c,
                    "chunk_page_start": row["page_start"], "chunk_page_end": row["page_end"],
                    "chunk_chars": len(chunk_text), "pdf_page_chars": len(page_text),
                    "shingle_overlap": overlap, "pdf_check": level,
                    "pdf_page_text_sample": page_text[:180],
                    "chunk_text_sample": chunk_text[:180]})

levels = Counter(c.get("pdf_check") for c in out)
by_level = {}
for c in out:
    by_level.setdefault(c.get("support_level", "unknown"), []).append(c)

# Stratified worksheet: all 36 unsupported-by-annotation citations + samples of the other two.
sample = [c for c in out if c["support_level"] == "no_annotated_support"]
sample += [c for c in out if c["support_level"] == "gold_annotated_page"][:8]
sample += [c for c in out if c["support_level"] == "point_keyword_overlap"][:8]

worksheet = []
answers = {r["id"]: r for r in results["records"]}
for c in sample:
    a = answers[c["question_id"]]
    worksheet.append({
        "question_id": c["question_id"], "question": a["question"],
        "answer": a.get("answer"),
        "citation": f"[{c['citation_index']}]", "source_id": c["source_id"],
        "source_filename": c["source_filename"], "pdf_pages": [c["page_start"], c["page_end"]],
        "chunk_id": c["chunk_id"], "support_level": c["support_level"],
        "pdf_check": c.get("pdf_check"), "shingle_overlap": c.get("shingle_overlap"),
        "chunk_text_sample": c.get("chunk_text_sample"),
        "pdf_page_text_sample": c.get("pdf_page_text_sample"),
    })

report = {
    "basis": "逐条引用对照原 PDF 物理页文本（PyMuPDF）+ 真实 chunk 原文；只测量引用原文可定位性，不测量语义支持",
    "citations_checked": len(out), "levels": dict(levels),
    "by_annotated_support": {k: dict(Counter(c.get("pdf_check") for c in v))
                             for k, v in by_level.items()},
    "review_worksheet_sample_size": len(sample),
    "review_worksheet_sample_ids": [f"{c['question_id']}[{c['citation_index']}]" for c in sample],
    "per_citation": out,
}
(ROOT / "logs" / f"gate5_pdf_citation_check{SUFFIX}.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
(ROOT / "logs" / f"gate5_manual_worksheet{SUFFIX}.json").write_text(
    json.dumps(worksheet, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({k: report[k] for k in ("citations_checked", "levels", "by_annotated_support",
                                         "review_worksheet_sample_size")}, ensure_ascii=False, indent=2))
