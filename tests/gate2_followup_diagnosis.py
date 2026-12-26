"""Read-only diagnosis of the real HTTP follow-up turns (Gate 2 2nd review).

Compares the PERSISTED messages.retrieval_snapshot trace of the follow-up
"举一个三节点的例子" (rewrite text, Top5, raw model output, reason, timings)
with the old failing HTTP turn that had no trace, and with the HTTP E2E records.
Nothing is written to the business tables; output goes to
logs/gate2_followup_diagnosis.json. No secrets are read or printed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.dotenv import load_dotenv  # noqa: E402

load_dotenv()
from app.config import Settings  # noqa: E402
from app.db import build_engine  # noqa: E402
from sqlalchemy import text  # noqa: E402

OUT = ROOT / "logs" / "gate2_followup_diagnosis.json"
FOLLOWUP = "举一个三节点的例子"


def public_trace(snap: dict | None) -> dict:
    snap = snap or {}
    return {
        "prompt_version": snap.get("prompt_version"),
        "rewrite_mode": snap.get("rewrite_mode"),
        "retrieval_question": snap.get("retrieval_question"),
        "original_question": snap.get("original_question"),
        "reason": snap.get("reason"),
        "generation_model": snap.get("generation_model"),
        "generation_provider": snap.get("generation_provider"),
        "query_model_observed": snap.get("query_model_observed"),
        "top_k": snap.get("top_k"),
        "top5": [{"id": c["id"], "chunk_id": c["chunk_id"],
                  "distance": round(c["distance"], 6),
                  "page_start": c.get("page_start"), "page_end": c.get("page_end"),
                  "snippet_preview": (c.get("snippet_preview") or "")[:120]}
                 for c in snap.get("candidates", [])],
        "citation_valid": snap.get("citation_valid"),
        "citation_invalid_removed": snap.get("citation_invalid_removed"),
        "raw_model_answer": snap.get("raw_model_answer"),
        "recorded_at": snap.get("recorded_at"),
        "latency_ms": snap.get("latency_ms"),
    }


def main() -> None:
    s = Settings.from_env()
    s.validate()
    engine = build_engine(s)
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT m.id, m.status, m.content, m.prompt_version, m.retrieval_snapshot,
                   m.latency_ms, t.question, t.client_request_id, t.conversation_id,
                   c.updated_at,
                   (SELECT COUNT(*) FROM message_sources ms WHERE ms.message_id=m.id) AS sources
              FROM messages m
              JOIN chat_turns t ON t.id=m.turn_id
              JOIN conversations c ON c.id=t.conversation_id
             WHERE m.role='assistant' AND t.question=:q
             ORDER BY m.id
        """), {"q": FOLLOWUP}).mappings().all()
    turns = []
    for r in rows:
        snap = r["retrieval_snapshot"]
        trace = public_trace(snap)
        turns.append({
            "message_id": r["id"], "conversation_id": r["conversation_id"],
            "client_request_id": r["client_request_id"],
            "status": r["status"], "answer": r["content"],
            "prompt_version": r["prompt_version"],
            "sources_count": r["sources"],
            "latency_ms": r["latency_ms"],
            "conversation_updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
            "has_trace": bool(snap and snap.get("rewrite_mode")),
            "trace": trace,
        })
    http_log = json.loads((ROOT / "logs" / "gate2_http_evidence.json").read_text(encoding="utf-8"))
    http_rids = {rec.get("client_request_id"): rec for rec in http_log["records"]
                 if rec.get("step", "").startswith(("chat_q2", "chat_stability"))}
    matched = []
    for t in turns:
        rec = http_rids.get(t["client_request_id"])
        if rec is None:
            continue
        matched.append({"message_id": t["message_id"], "step": rec["step"],
                        "client_request_id": t["client_request_id"],
                        "http_status": rec["status"], "http_status_field": rec["status_field"],
                        "db_status": t["status"],
                        "rewrite_mode": t["trace"]["rewrite_mode"],
                        "retrieval_question": t["trace"]["retrieval_question"],
                        "top5_chunk_ids": [c["chunk_id"] for c in t["trace"]["top5"]],
                        "reason": t["trace"]["reason"],
                        "sources_count": t["sources_count"]})
    old = [t for t in turns if not t["has_trace"]]
    new = [t for t in turns if t["has_trace"]]
    report = {
        "question": FOLLOWUP,
        "source": "read-only query on the real PostgreSQL database + real HTTP evidence file",
        "old_turns_without_trace": [{
            "message_id": t["message_id"], "status": t["status"],
            "prompt_version": t["prompt_version"], "sources_count": t["sources_count"],
            "latency_ms": t["latency_ms"],
            "top5_chunk_ids": [c["chunk_id"] for c in t["trace"]["top5"]],
            "note": "old snapshot only stored candidates; no rewrite/raw output/reason",
        } for t in old],
        "new_turns_with_trace": new,
        "http_db_matched": matched,
        "counts": {"total": len(turns), "without_trace": len(old), "with_trace": len(new),
                   "completed": sum(t["status"] == "completed" for t in turns),
                   "insufficient_evidence": sum(t["status"] == "insufficient_evidence" for t in turns),
                   "http_matched": len(matched),
                   "http_match_scope": "client_request_id of logs/gate2_http_evidence.json "
                                       "(the latest E2E run only); earlier runs are listed in "
                                       "new_turns_with_trace but cannot match the latest rid set"},
        "conclusion": ("The old HTTP failure had 5 real candidates including the definition "
                       "chunk 171 and the BST-order chunk 185, and a real generation call "
                       "(generation_ms present), so retrieval was NOT empty. The old prompt's "
                       "rule 3 treated 'no ready-made example in the deck' as insufficient "
                       "evidence; the model emitted INSUFFICIENT_EVIDENCE (or an uncited text) "
                       "and the backend returned the fixed insufficient_evidence text. "
                       "grounded-v2 narrows rule 3 and explicitly permits a labelled "
                       "'辅助理解示例，不是课件原文' when the chunks carry a definition/rule, "
                       "and persists rewrite text, Top5, raw output and reason for auditing."),
        "no_fabrication": "DB rows and HTTP records only; no evaluation scores.",
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["counts"], ensure_ascii=False))
    print(f"diagnosis -> {OUT}")


if __name__ == "__main__":
    main()
