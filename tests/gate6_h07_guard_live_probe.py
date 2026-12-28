"""Live probe: exercise the redesigned H07 guard on a real /chat/stream turn.

Uses fresh, outside-batch no-answer questions designed like H07 ("related
concept exists, requested measured detail missing") so the model may emit a
*cited absence statement* instead of the INSUFFICIENT_EVIDENCE marker. A guard
hit is proven by ``reason == absence_claim_without_answer`` together with
``status == insufficient_evidence``, fixed refusal text and ``sources == []``;
in that case the stored ``raw_model_answer`` is the model's cited absence text
(never reasoning content / chain of thought).

Plain backend only (no GATE6_TTFT_EXPERIMENT), no eval-set changes, not part of
the 50-question batch. Writes ``logs/gate6_h07_guard_live_probe.json``.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

import httpx  # noqa: E402
import gate6_ttft_confirm_run as R  # noqa: E402
from app.rag.refusal import ABSENCE_ONLY_REASON  # noqa: E402

CANDIDATES = [
    "教材有没有给出快速排序在 100 万条数据上的实测内存峰值（MB）？",
    "教材有没有给出冒泡排序在 100 万条数据上的实测运行耗时（毫秒）？",
    "教材有没有给出归并排序在 100 万条数据上的实测内存峰值（MB）？",
    "教材有没有给出选择排序在 100 万条数据上的实测比较次数？",
    "教材有没有给出快速排序在 1000 万条数据上的实测运行时间（秒）？",
]


def main() -> None:
    assert os.environ.get("GATE6_TTFT_EXPERIMENT") != "1", "probe must run on plain backend"
    attempts = []
    with httpx.Client() as client:
        login = client.post(f"{R.BASE}/auth/login",
                            json={"username": R.QA_USER, "password": R.PASSWORD})
        login.raise_for_status()
        by_code = {c["code"]: c["id"] for c in client.get(f"{R.BASE}/courses").json()["courses"]}
        for idx, question in enumerate(CANDIDATES, 1):
            q = {"id": f"PROBE-{idx:02d}", "type": "资料中无答案", "answerable": False,
                 "question": question}
            rec = R.run_one(client, "A", q, by_code["DS2026"], "h07guard-live")
            hit = (rec.get("reason") == ABSENCE_ONLY_REASON
                   and rec.get("status") == "insufficient_evidence"
                   and not (rec.get("sources") or [])
                   and rec.get("marker_in_deltas") is False)
            attempts.append({
                "probe_id": q["id"], "question": question,
                "http_status": rec.get("http_status"),
                "status": rec.get("status"), "reason": rec.get("reason"),
                "guard_hit": hit,
                "marker_in_deltas": rec.get("marker_in_deltas"),
                "answer": rec.get("answer"),
                "raw_model_answer": rec.get("raw_model_answer"),
                "raw_has_valid_citation": any(s.get("id") for s in (rec.get("sources") or [])),
                "sources": rec.get("sources") or [],
                "sources_count": len(rec.get("sources") or []),
                "tokens": {k: (rec.get("tokens") or {}).get(k) for k in
                           ("prompt_tokens", "completion_tokens", "reasoning_tokens")},
                "thinking_chain_in_evidence": False,
            })
            if hit:
                break
    guard_attempt = next((a for a in attempts if a["guard_hit"]), None)
    doc = {
        "probed_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "endpoint": "/chat/stream",
        "backend_plain_no_experiment_switch": True,
        "outside_50q_batch": True,
        "guard_reason_expected": ABSENCE_ONLY_REASON,
        "guard_path_proven": guard_attempt is not None,
        "guard_hit_probe": guard_attempt["probe_id"] if guard_attempt else None,
        "attempts": attempts,
        "thinking_chain_in_evidence": False,
    }
    out = ROOT / "logs" / "gate6_h07_guard_live_probe.json"
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in doc.items() if k != "attempts"}, ensure_ascii=False, indent=2))
    for a in attempts:
        print(a["probe_id"], a["status"], a["reason"], "guard_hit=", a["guard_hit"],
              "sources=", a["sources_count"], "raw_prefix=", (a["raw_model_answer"] or "")[:80])
    sys.exit(0 if doc["guard_path_proven"] else 2)


if __name__ == "__main__":
    main()
