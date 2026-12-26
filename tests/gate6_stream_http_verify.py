"""Gate 6 A2: final real-HTTP streaming evidence (no mocks, no canned answers).

Against a RUNNING uvicorn + real PostgreSQL + real qwen3.8-flash:
  1. a normal question in a fresh conversation -> real delta timeline, TTFT,
     completed written only in the final event;
  2. a refusal question in a fresh conversation -> internal marker suppressed,
     no marker text in any delta and no fake typing;
  3. idempotent replay with the SAME client_request_id -> same message_id;
  4. DB read-back of the turns + the interrupted turn 310 (retryable failed).

Output: logs/gate6_stream_http_final.json (no password / key / cookie values).
"""
from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import Settings  # noqa: E402
from app.dotenv import find_dotenv, parse_dotenv  # noqa: E402

BASE = "http://127.0.0.1:8000"
OUT = ROOT / "logs" / "gate6_stream_http_final.json"
values, _ = parse_dotenv(find_dotenv())
PASSWORD = values["DEMO_STUDENT_PASSWORD"]
for k, v in values.items():
    __import__("os").environ.setdefault(k, str(v))
ENGINE = create_engine(Settings.from_env().database_url)

MARKER = "INSUFFICIENT_EVIDENCE"


def stream(client, payload):
    """Return (events, metric_block, wall_ms) of one real NDJSON turn."""
    started = time.perf_counter()
    events = []
    metrics = {}
    with client.stream("POST", f"{BASE}/chat/stream", json=payload,
                       timeout=180) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.strip():
                continue
            ev = json.loads(line)
            events.append(ev)
            if ev.get("metrics"):
                metrics = ev["metrics"]
    return events, metrics, round((time.perf_counter() - started) * 1000, 2)


def summarise(events, metrics, wall_ms):
    counts = {}
    for e in events:
        counts[e["event"]] = counts.get(e["event"], 0) + 1
    delta_text = "".join(e["data"].get("text", "") for e in events if e["event"] == "delta")
    final = next((e["data"] for e in events if e["event"] == "final"), None)
    error = next((e["data"] for e in events if e["event"] == "error"), None)
    return {
        "events": counts,
        "delta_chars": len(delta_text),
        "marker_in_deltas": MARKER in delta_text,
        "marker_in_final": bool(final and MARKER in json.dumps(final, ensure_ascii=False)),
        "final_status": final.get("status") if final else (error or {}).get("status"),
        "final_message_id": final.get("message_id") if final else (error or {}).get("message_id"),
        "final_sources": len(final.get("sources", [])) if final else 0,
        "metrics": metrics,
        "error": error,
        "http_ms": wall_ms,
    }


def db_state(turn_ids):
    with ENGINE.connect() as c:
        rows = c.execute(text("""
            SELECT id, status, error_code, assistant_message_id
              FROM chat_turns WHERE id = ANY(:ids) ORDER BY id
        """), {"ids": list(turn_ids)}).mappings().all()
        msgs = c.execute(text("""
            SELECT m.id, m.role, m.status, left(m.content, 40) AS head
              FROM messages m WHERE m.id = ANY(:ids) ORDER BY m.id
        """), {"ids": [r["assistant_message_id"] for r in rows]}).mappings().all()
    return {"turns": [dict(r) for r in rows], "assistant_messages": [dict(m) for m in msgs]}


def main():
    out = {"base": BASE, "model_from_env": values.get("GENERATION_MODEL"),
           "prompt_version": values.get("PROMPT_VERSION"),
           "password_in_evidence": False}
    with httpx.Client() as client:
        login = client.post(f"{BASE}/auth/login",
                            json={"username": "gate2_demo", "password": PASSWORD})
        login.raise_for_status()
        out["login_status"] = login.status_code

        rid = uuid.uuid4().hex
        conv = client.post(f"{BASE}/conversations", json={"course_id": 1}).json()["conversation_id"]
        events, metrics, ms = stream(client, {"course_id": 1, "conversation_id": conv,
                                              "question": "什么是插入排序", "client_request_id": rid})
        out["answer_stream"] = summarise(events, metrics, ms)
        a = out["answer_stream"]
        assert a["events"].get("meta") == 1 and a["events"].get("final") == 1
        assert a["events"].get("stage") == 2 and a["events"].get("delta", 0) >= 8
        assert a["final_status"] == "completed" and a["final_sources"] > 0
        assert not a["marker_in_deltas"] and not a["marker_in_final"]
        assert a["metrics"].get("ttft_ms", 0) > 0 and a["metrics"].get("stream_deltas", 0) >= 8
        assert a["metrics"].get("stream_deltas_forwarded", 0) > 0
        print("answer_stream OK", a["events"], a["metrics"])

        replay, replay_metrics, replay_ms = stream(client, {
            "course_id": 1, "conversation_id": conv,
            "question": "什么是插入排序", "client_request_id": rid})
        out["idempotent_replay"] = summarise(replay, replay_metrics, replay_ms)
        assert out["idempotent_replay"]["final_message_id"] == a["final_message_id"]
        assert out["idempotent_replay"]["events"].get("delta") is None
        print("idempotent_replay OK", out["idempotent_replay"]["final_message_id"])

        conv2 = client.post(f"{BASE}/conversations", json={"course_id": 1}).json()["conversation_id"]
        bad, bad_metrics, bad_ms = stream(client, {
            "course_id": 1, "conversation_id": conv2,
            "question": "量子计算在本课程资料里是怎么定义的？",
            "client_request_id": uuid.uuid4().hex})
        out["refusal_stream"] = summarise(bad, bad_metrics, bad_ms)
        b = out["refusal_stream"]
        assert b["final_status"] == "insufficient_evidence"
        assert not b["marker_in_deltas"] and not b["marker_in_final"]
        assert b["delta_chars"] == 0, "refusal must not fake a typing stream"
        assert b["metrics"].get("stream_marker_suppressed") is True, \
            f"marker suppression metric: {b['metrics']}"
        print("refusal_stream OK", b["events"], b["metrics"])

    with ENGINE.connect() as c:
        turns = c.execute(text("""
            SELECT id FROM chat_turns WHERE assistant_message_id IN (:m1, :m2)
        """), {"m1": a["final_message_id"],
               "m2": b["final_message_id"]}).mappings().all()
    ids = sorted({r["id"] for r in turns} | {310})
    out["db_state"] = db_state(ids)
    assert any(t["status"] == "completed" for t in out["db_state"]["turns"])
    assert any(t["id"] == 310 and t["status"] == "failed"
               and t["error_code"] == "GENERATION_FAILED" for t in out["db_state"]["turns"]), \
        "interrupted turn must be failed, never left as a stale pending lease"
    out["ok"] = True
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("GATE6_STREAM_HTTP PASS ->", OUT)


if __name__ == "__main__":
    main()
