"""Gate 6 TTFT full 50-question confirmation: REAL POST /chat/stream, both arms.

Design fixed in eval/gate6_ttft_confirm_preregistration.json:
  * original 50 questions (eval/gate5_question_set.json), unchanged
  * 10 held-out no-answer questions (eval/gate5_heldout_set.json), unchanged
  * arm A = thinking-on (no header, byte-for-byte production payload)
  * arm B = thinking-off (ONLY X-Gate6-Thinking: off -> enable_thinking=false)
  * fresh conversation per question per arm; odd question A->B, even B->A
  * no reasoning_content / chain-of-thought is ever recorded: only the visible
    sanitized answer, token counts (incl. reasoning_tokens count), timing,
    status and sources.

Writes logs/gate6_ttft_confirm_raw_results.json incrementally after each run.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import Settings  # noqa: E402
from app.dotenv import find_dotenv, load_dotenv, parse_dotenv  # noqa: E402

load_dotenv()
VALUES, _ = parse_dotenv(find_dotenv())
SETTINGS = Settings.from_env()
ENGINE = create_engine(SETTINGS.database_url)
BASE = "http://127.0.0.1:8000"
QA_USER = VALUES.get("GATE3_QA_USERNAME", "gate3_ui_qa")
PASSWORD = VALUES["GATE3_QA_PASSWORD"]
PRE = ROOT / "eval" / "gate6_ttft_confirm_preregistration.json"
QSET = ROOT / "eval" / "gate5_question_set.json"
HELDOUT = ROOT / "eval" / "gate5_heldout_set.json"
FREEZE = json.loads((ROOT / "logs" / "gate5_frozen_config.json").read_text(encoding="utf-8"))
OUT = ROOT / "logs" / "gate6_ttft_confirm_raw_results.json"
MARKER = "INSUFFICIENT_EVIDENCE"


def freeze_state() -> dict:
    """Prove frozen RAG contract unchanged; chat.py equals HEAD 09c6402."""
    now = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()[:32]
           for p in FREEZE["source_sha256"]}
    head_chat = hashlib.sha256(subprocess.check_output(
        ["git", "show", "HEAD:backend/app/rag/chat.py"])).hexdigest()[:32]
    unchanged = [p for p, h in FREEZE["source_sha256"].items() if now[p] == h]
    assert set(now) - set(unchanged) == {"backend/app/rag/chat.py"}, \
        "an unexpected frozen RAG source file changed"
    assert now["backend/app/rag/chat.py"] == head_chat, \
        "chat.py changed since HEAD (09c6402/checkpoint) during this experiment"
    cfg = FREEZE["config"]
    assert SETTINGS.prompt_version == cfg["prompt_version"] == "grounded-v3"
    assert SETTINGS.top_k == cfg["top_k"] == 5
    assert SETTINGS.chunk_size == cfg["chunk_size"] == 800
    assert SETTINGS.chunk_overlap == cfg["chunk_overlap"] == 120
    assert SETTINGS.embedding_model == cfg["model"] == "text-embedding-v4"
    assert SETTINGS.embedding_dim == cfg["dim"] == 1024
    assert SETTINGS.generation_model == cfg["generation_model"] == "qwen3.8-flash"
    assert SETTINGS.space_id == cfg["space_id"]
    with ENGINE.connect() as conn:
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
        assert corpus == FREEZE["corpus"], "frozen corpus changed; arms not comparable"
    return {"frozen_source_hashes_unchanged": unchanged,
            "chat_py_equals_head": True,
            "frozen_config": {k: getattr(SETTINGS, k, None) for k in
                              ("prompt_version", "top_k", "chunk_size", "chunk_overlap",
                               "embedding_model", "embedding_dim", "generation_model")},
            "space_id": SETTINGS.space_id, "corpus_ok": True}


def db_trace(message_id: int | None) -> dict:
    """Read real usage + full retrieval candidates from the assistant message snapshot."""
    if not message_id:
        return {}
    with ENGINE.connect() as conn:
        row = conn.execute(text("""
            SELECT status, prompt_version, generation_model, retrieval_snapshot, latency_ms
              FROM messages WHERE id=:m AND role='assistant'
        """), {"m": message_id}).mappings().first()
    if row is None:
        return {}
    snap = row["retrieval_snapshot"] or {}
    return {"usage": snap.get("generation_usage") or {},
            "latency": row["latency_ms"] or {},
            "prompt_version": row["prompt_version"] or snap.get("prompt_version"),
            "generation_model": row["generation_model"] or snap.get("generation_model"),
            "top_k": snap.get("top_k"),
            "reason": snap.get("reason"),
            "raw_model_answer": snap.get("raw_model_answer"),
            "retrieval_question": snap.get("retrieval_question"),
            "rewrite_mode": snap.get("rewrite_mode"),
            "candidates": [{"id": c.get("id"), "chunk_id": c.get("chunk_id"),
                            "source_filename": c.get("source_filename"),
                            "page_start": c.get("page_start"), "page_end": c.get("page_end"),
                            "distance": c.get("distance"),
                            "snippet_preview": c.get("snippet_preview")}
                           for c in (snap.get("candidates") or [])],
            "message_status": row["status"]}


def run_one(client, arm: str, q: dict, course_id: int, prefix: str) -> dict:
    conv = client.post(f"{BASE}/conversations", json={"course_id": course_id})
    conv.raise_for_status()
    conv_id = conv.json()["conversation_id"]
    rid = prefix + "-" + uuid.uuid4().hex[:16]
    payload = {"course_id": course_id, "conversation_id": conv_id,
               "question": q["question"], "client_request_id": rid}
    headers = {"X-Gate6-Thinking": "off"} if arm == "B" else {}
    t0 = time.perf_counter()
    events, ttft_ms, first_delta_at = [], None, None
    http_status = None
    try:
        with client.stream("POST", f"{BASE}/chat/stream", json=payload,
                           headers=headers, timeout=240) as resp:
            http_status = resp.status_code
            for line in resp.iter_lines():
                if not line.strip():
                    continue
                ev = json.loads(line)
                if ev.get("event") == "delta" and first_delta_at is None:
                    first_delta_at = (time.perf_counter() - t0) * 1000
                events.append(ev)
    except Exception as exc:
        return {"arm": arm, "id": q["id"], "type": q["type"], "answerable": q["answerable"],
                "question": q["question"], "course_id": course_id,
                "conversation_id": conv_id, "client_request_id": rid,
                "http_status": http_status,
                "ttft_ms": round(first_delta_at, 2) if first_delta_at else None,
                "total_ms": round((time.perf_counter() - t0) * 1000, 2),
                "transport_error": f"{type(exc).__name__}: {str(exc)[:200]}",
                "events": {"delta": sum(1 for e in events if e.get("event") == "delta")}}
    total_ms = round((time.perf_counter() - t0) * 1000, 2)
    counts: dict[str, int] = {}
    for e in events:
        counts[e["event"]] = counts.get(e["event"], 0) + 1
    delta_text = "".join(e["data"].get("text", "") for e in events
                         if e["event"] == "delta")
    final = next((e for e in events if e["event"] == "final"), None)
    error = next((e["data"] for e in events if e["event"] == "error"), None)
    data = final["data"] if final else {}
    metrics = (final.get("metrics") or {}) if final else {}
    trace = db_trace(data.get("message_id") or (error or {}).get("message_id"))
    usage = trace.get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    candidates = trace.get("candidates") or []
    return {
        "arm": arm, "id": q["id"], "type": q["type"], "answerable": q["answerable"],
        "question": q["question"], "course_id": course_id,
        "conversation_id": conv_id, "client_request_id": rid,
        "http_status": http_status,
        "ttft_ms": round(first_delta_at, 2) if first_delta_at else None,
        "server_ttft_ms": metrics.get("ttft_ms"),
        "total_ms": total_ms,
        "events": counts, "delta_chars": len(delta_text),
        "marker_in_deltas": MARKER in delta_text,
        "status": data.get("status") or (error or {}).get("status"),
        "answer": data.get("answer") or "",
        "sources": data.get("sources") or [],
        "message_id": data.get("message_id") or (error or {}).get("message_id"),
        "turn_id": data.get("turn_id"),
        "code": (error or {}).get("code"), "error_message": (error or {}).get("message"),
        "tokens": {
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "reasoning_tokens": details.get("reasoning_tokens"),
            "reasoning_tokens_field_present": "reasoning_tokens" in details,
        },
        "metrics": metrics,
        "server_latency": trace.get("latency") or {},
        "prompt_version": trace.get("prompt_version"),
        "generation_model": trace.get("generation_model"),
        "top_k": trace.get("top_k"),
        "reason": trace.get("reason"),
        "raw_model_answer": trace.get("raw_model_answer"),
        "retrieval_question": trace.get("retrieval_question"),
        "rewrite_mode": trace.get("rewrite_mode"),
        "retrieval_chunk_ids": [c.get("chunk_id") for c in candidates],
        "candidates": candidates,
        "error": error,
        "thinking_chain_in_evidence": False,
    }


def arm_order(index: int) -> list[str]:
    """Pre-registered order balance: odd questions A->B, even questions B->A."""
    return ["A", "B"] if index % 2 == 1 else ["B", "A"]


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    out_path = Path(args.out)
    assert os.environ.get("GATE6_TTFT_EXPERIMENT") == "1", "server must run with experiment env"
    main_qs = json.loads(QSET.read_text(encoding="utf-8"))["questions"]
    heldout_qs = json.loads(HELDOUT.read_text(encoding="utf-8"))["questions"]
    assert len(main_qs) == 50 and len(heldout_qs) == 10
    doc = {
        "run_started_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "endpoint": "/chat/stream", "base": BASE,
        "preregistration": str(PRE.relative_to(ROOT)).replace("\\", "/"),
        "question_set": str(QSET.relative_to(ROOT)).replace("\\", "/"),
        "heldout_set": str(HELDOUT.relative_to(ROOT)).replace("\\", "/"),
        "account": QA_USER, "password_in_evidence": False, "no_mock": True,
        "thinking_chain_in_evidence": False,
        "freeze": freeze_state(),
        "arms": json.loads(PRE.read_text(encoding="utf-8"))["arms"],
        "order_balance_rule": "odd questions A->B, even questions B->A; fresh conversation each run",
        "records": [], "heldout_records": [],
    }
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with httpx.Client() as client:
        login = client.post(f"{BASE}/auth/login",
                            json={"username": QA_USER, "password": PASSWORD})
        assert login.status_code == 200, f"QA login failed: {login.status_code}"
        courses = client.get(f"{BASE}/courses").json()["courses"]
        by_code = {c["code"]: c["id"] for c in courses}

        # Plumbing smoke check (NOT part of the 50/heldout observations):
        # B must really disable reasoning; A must keep it.
        smoke_q = {"id": "SMOKE", "type": "probe", "answerable": True,
                   "question": "只回复两个字：可用"}
        smoke = {}
        for arm in ("A", "B"):
            s = run_one(client, arm, smoke_q, by_code["DS2026"], "ttftc-smoke")
            rt = (s.get("tokens") or {}).get("reasoning_tokens")
            smoke[arm] = {"status": s.get("status"), "reasoning_tokens": rt,
                          "reasoning_tokens_field_present": (s.get("tokens") or {}).get(
                              "reasoning_tokens_field_present"),
                          "ttft_ms": s.get("ttft_ms")}
        assert smoke["A"]["reasoning_tokens"] and not smoke["B"]["reasoning_tokens"], \
            f"experiment switch not effective: {smoke}"
        doc["plumbing_smoke"] = {"note": "not part of the 50-question / held-out distributions",
                                 "result": smoke, "switch_effective": True}
        out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("PLUMBING_SMOKE", json.dumps(smoke, ensure_ascii=False), flush=True)

        for i, q in enumerate(main_qs, 1):
            course_id = by_code[q.get("course_code", "DS2026")]
            for arm in arm_order(i):
                rec = run_one(client, arm, q, course_id, "ttftc")
                rec["question_index"] = i
                rec["arm_order"] = arm_order(i)
                doc["records"].append(rec)
                out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
                print(f"[main {len(doc['records']):03d}/100 {arm} {q['id']} order={'A>B' if i % 2 else 'B>A'}] "
                      f"ttft={rec['ttft_ms']} total={rec['total_ms']} status={rec['status']} "
                      f"reasoning_tokens={(rec.get('tokens') or {}).get('reasoning_tokens')} "
                      f"sources={len(rec.get('sources') or [])}", flush=True)

        for i, q in enumerate(heldout_qs, 1):
            course_id = by_code[q.get("course_code", "DS2026")]
            for arm in arm_order(i):
                rec = run_one(client, arm, q, course_id, "ttftc-h")
                rec["question_index"] = i
                rec["arm_order"] = arm_order(i)
                doc["heldout_records"].append(rec)
                out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
                print(f"[heldout {len(doc['heldout_records']):02d}/20 {arm} {q['id']}] "
                      f"ttft={rec['ttft_ms']} total={rec['total_ms']} status={rec['status']} "
                      f"reasoning_tokens={(rec.get('tokens') or {}).get('reasoning_tokens')} "
                      f"sources={len(rec.get('sources') or [])}", flush=True)

    doc["run_finished_at"] = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    doc["records_count"] = len(doc["records"])
    doc["heldout_count"] = len(doc["heldout_records"])
    doc["complete"] = (doc["records_count"] == 100 and doc["heldout_count"] == 20)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("GATE6_TTFT_CONFIRM_RUN", "COMPLETE" if doc["complete"] else "INCOMPLETE",
          "main", doc["records_count"], "heldout", doc["heldout_count"], "->", out_path)


if __name__ == "__main__":
    main()
