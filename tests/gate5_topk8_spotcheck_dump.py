"""Build the maintainer-side semantic spot-check worksheet for the TOP_K=8 round.

Stratified sample: 14 no_annotated_support + 5 gold_annotated_page + 5
point_keyword_overlap, drawn from the REAL round-2 citations. Prints the
answer, the real chunk text and the real PDF page text so verdicts are grounded.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402

load_dotenv()
engine = create_engine(Settings.from_env().database_url)
results = json.loads((ROOT / "logs" / "gate5_topk8_results.json").read_text(encoding="utf-8"))
check = json.loads((ROOT / "logs" / "gate5_pdf_citation_check_topk8.json").read_text(encoding="utf-8"))
answers = {r["id"]: r for r in results["records"]}
with engine.connect() as conn:
    chunks = {r["id"]: r["content"] for r in conn.execute(
        text("SELECT id, content FROM chunks")).mappings().all()}

cites = check["per_citation"]
sample = ([c for c in cites if c["support_level"] == "no_annotated_support"][:14]
          + [c for c in cites if c["support_level"] == "gold_annotated_page"][:5]
          + [c for c in cites if c["support_level"] == "point_keyword_overlap"][:5])

lines = []
for c in sample:
    a = answers[c["question_id"]]
    lines.append("=" * 100)
    lines.append(f"KEY {c['question_id']}[{c['citation_index']}] level={c['support_level']} "
                 f"pdf_check={c['pdf_check']} shingle={c.get('shingle_overlap')} "
                 f"file={c['source_filename']} pages={c['page_start']}-{c['page_end']} "
                 f"chunk={c['chunk_id']} chunk_pages={c.get('chunk_page_start')}-{c.get('chunk_page_end')}")
    lines.append(f"Q: {a['question']}")
    lines.append(f"ANSWER: {(a.get('answer') or '').replace(chr(10), ' | ')}")
    lines.append(f"CHUNK: {(chunks.get(c['chunk_id']) or '').replace(chr(10), ' | ')[:900]}")
    lines.append(f"PDF_PAGE_SAMPLE: {c.get('pdf_page_text_sample', '')[:300]}")
lines.append(f"SAMPLE_SIZE {len(sample)}")
out = ROOT / "logs" / "gate5_topk8_semantic_dump.txt"
out.write_text("\n".join(lines), encoding="utf-8")
(ROOT / "logs" / "gate5_topk8_semantic_sample.json").write_text(
    json.dumps([{"key": f"{c['question_id']}[{c['citation_index']}]",
                 "level": c["support_level"], "pdf_check": c["pdf_check"],
                 "chunk_id": c["chunk_id"], "source_filename": c["source_filename"],
                 "pages": [c["page_start"], c["page_end"]],
                 "shingle_overlap": c.get("shingle_overlap")} for c in sample],
               ensure_ascii=False, indent=2), encoding="utf-8")
print("sample_size", len(sample), "->", out)
