"""Gate 5 first-round baseline: run all 50 annotated questions on the REAL stack.

No mocks, no replay, no cached answers. Each question gets a fresh conversation
in DS2026 and one real POST /chat (real embedding -> real pgvector Top5 ->
qwen3.8-flash -> real citation snapshots in PostgreSQL).

Writes logs/gate5_baseline_results.json incrementally (one write per question),
so an interrupted run is never silently turned into a made-up full result.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.dotenv import find_dotenv, load_dotenv, parse_dotenv  # noqa: E402

load_dotenv()
settings = Settings.from_env()
engine = create_engine(settings.database_url)
BASE = "http://127.0.0.1:8000"
VALUES, _ = parse_dotenv(find_dotenv())
QA_USER = VALUES.get("GATE3_QA_USERNAME", "gate3_ui_qa")
PASSWORD = VALUES["GATE3_QA_PASSWORD"]
SET_PATH = ROOT / "eval" / "gate5_question_set.json"
OUT = ROOT / "logs" / "gate5_baseline_results.json"
FREEZE = json.loads((ROOT / "logs" / "gate5_frozen_config.json").read_text(encoding="utf-8"))

SOURCE_FILES = FREEZE["source_sha256"]


def check_freeze(expected_top_k: int = 5) -> dict:
    """Abort if anything except the single variable (TOP_K) changed.

    The frozen baseline config file is never edited; only the runtime TOP_K may
    differ (single-variable experiment), and that difference is asserted and
    recorded in the run's results file.
    """
    now = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()[:32] for p in SOURCE_FILES}
    assert now == FREEZE["source_sha256"], "frozen RAG source files changed; baseline not comparable"
    assert settings.prompt_version == FREEZE["config"]["prompt_version"] == "grounded-v3"
    assert FREEZE["config"]["top_k"] == 5, "frozen baseline config must stay TOP_K=5"
    assert settings.top_k == expected_top_k
    assert settings.embedding_model == FREEZE["config"]["model"]
    assert settings.embedding_dim == FREEZE["config"]["dim"] == 1024
    assert settings.generation_model == FREEZE["config"]["generation_model"]
    assert settings.space_id == FREEZE["config"]["space_id"]
    with engine.connect() as conn:
        corpus = [dict(r) for r in conn.execute(text("""
            SELECT co.code AS course_code, d.name AS document_name, dv.id AS version_id,
                   dv.version_no, dv.status, dv.is_current, dv.source_filename,
                   dv.content_sha256, dv.embedding_space_id, dv.embedding_dim,
                   (SELECT COUNT(*) FROM chunks c WHERE c.document_version_id=dv.id) AS chunks,
                   (SELECT COUNT(*) FROM chunks c WHERE c.document_version_id=dv.id
                      AND c.embedding IS NOT NULL) AS vectorized
              FROM document_versions dv JOIN documents d ON d.id=dv.document_id
              JOIN courses co ON co.id=d.course_id
             WHERE dv.is_current AND dv.status='ready' ORDER BY dv.id
        """)).mappings().all()]
        assert corpus == FREEZE["corpus"], "frozen corpus changed; baseline not comparable"
        assert conn.execute(text("""
            SELECT COUNT(*) FROM chunks c JOIN document_versions dv ON dv.id=c.document_version_id
              JOIN documents d ON d.id=dv.document_id
             WHERE c.course_id IS DISTINCT FROM d.course_id
        """)).scalar_one() == 0
    return {"source_sha256_ok": True, "corpus_ok": True, "chunk_course_consistent": True,
            "config": FREEZE["config"]}


def db_trace(message_id: int | None) -> dict:
    if not message_id:
        return {}
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT m.status, m.prompt_version, m.generation_model, m.retrieval_snapshot,
                   m.latency_ms
              FROM messages m WHERE m.id=:m AND m.role='assistant'
        """), {"m": message_id}).mappings().first()
    if row is None:
        return {}
    snap = row["retrieval_snapshot"] or {}
    return {
        "message_status": row["status"],
        "prompt_version": row["prompt_version"],
        "generation_model": row["generation_model"],
        "reason": snap.get("reason"),
        "raw_model_answer": snap.get("raw_model_answer"),
        "retrieval_question": snap.get("retrieval_question"),
        "rewrite_mode": snap.get("rewrite_mode"),
        "latency_ms": row["latency_ms"] or {},
        "candidates": [{"id": c.get("id"), "chunk_id": c.get("chunk_id"),
                        "source_filename": c.get("source_filename"),
                        "page_start": c.get("page_start"), "page_end": c.get("page_end"),
                        "distance": c.get("distance"),
                        "snippet_preview": c.get("snippet_preview")}
                       for c in (snap.get("candidates") or [])],
    }


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="only first N questions (probe)")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--top-k", type=int, default=5, help="expected runtime TOP_K (single variable)")
    ap.add_argument("--question-set", default=str(SET_PATH))
    ap.add_argument("--course", default="DS2026")
    ap.add_argument("--purpose", default="第 5 关第一轮基线：50 题真实 /chat 运行记录（每题独立新会话）")
    args = ap.parse_args()
    out_path = Path(args.out)
    frozen = check_freeze(args.top_k)
    qs = json.loads((ROOT / args.question_set).read_text(encoding="utf-8"))["questions"]
    if args.limit:
        qs = qs[:args.limit]
    elif args.question_set == str(SET_PATH):
        assert len(qs) == 50
    results = {
        "run_started_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "purpose": args.purpose,
        "question_set": str(args.question_set),
        "runtime_config": {"top_k": settings.top_k, "prompt_version": settings.prompt_version,
                           "generation_model": settings.generation_model,
                           "embedding_model": settings.embedding_model,
                           "embedding_dim": settings.embedding_dim,
                           "space_id": settings.space_id,
                           "chunk_size": settings.chunk_size,
                           "chunk_overlap": settings.chunk_overlap},
        "frozen": frozen,
        "account": QA_USER,
        "password_in_evidence": False,
        "no_mock": True,
        "records": [],
    }
    client = httpx.Client(base_url=BASE, timeout=180)
    r = client.post("/auth/login", json={"username": QA_USER, "password": PASSWORD})
    assert r.status_code == 200, f"QA login failed: {r.status_code}"
    courses = client.get("/courses").json()["courses"]
    by_code = {c["code"]: c["id"] for c in courses}

    for i, q in enumerate(qs, 1):
        course_id = by_code[q.get("course_code", args.course)]
        conv = client.post("/conversations", json={"course_id": course_id})
        assert conv.status_code == 200, conv.text
        conv_id = conv.json()["conversation_id"]
        rid = "gate5-" + uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        resp = client.post("/chat", json={
            "course_id": course_id, "conversation_id": conv_id,
            "question": q["question"], "client_request_id": rid,
        })
        http_ms = round((time.perf_counter() - t0) * 1000, 2)
        body = resp.json()
        trace = db_trace(body.get("message_id"))
        rec = {
            "id": q["id"], "type": q["type"], "answerable": q["answerable"],
            "question": q["question"], "conversation_id": conv_id,
            "client_request_id": rid, "course_id": course_id,
            "http_status": resp.status_code, "http_total_ms": http_ms,
            "status": body.get("status"), "answer": body.get("answer"),
            "sources": body.get("sources"), "message_id": body.get("message_id"),
            "turn_id": body.get("turn_id"),
            "code": body.get("code"), "message": body.get("message"),
            "gold_chunk_ids": q.get("gold_chunk_ids", []),
            "gold_evidence": [{"source_filename": g["source_filename"], "page": g["page"],
                               "gold_chunk_ids": g.get("gold_chunk_ids", [])}
                              for g in q.get("gold_evidence", [])],
            "reference_points": q.get("reference_points", []),
            "no_answer_subtype": q.get("no_answer_subtype"),
            "absence_verified": q.get("absence_verified"),
            "expected": q.get("expected"),
            **trace,
            "top5": (trace.get("candidates") or [])[:5],  # convenience: ranked first 5
        }
        results["records"].append(rec)
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"n": i, "id": q["id"], "status": rec["status"],
                          "http_ms": http_ms, "sources": len(rec["sources"] or []),
                          "top5": len(rec.get("top5") or []),
                          "reason": rec.get("reason")}, ensure_ascii=False), flush=True)
    client.close()
    results["run_finished_at"] = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    results["records_count"] = len(results["records"])
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DONE records={results['records_count']} -> {out_path}")


if __name__ == "__main__":
    main()
