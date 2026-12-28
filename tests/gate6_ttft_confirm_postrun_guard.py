"""Post-run guard: with a plain backend (NO GATE6_TTFT_EXPERIMENT), the
X-Gate6-Thinking: off experiment header must be ignored (thinking stays on).

Sends ONE probe request with the header and checks reasoning_tokens > 0.
The probe is NOT part of the 50-question / held-out distributions.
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

OUT = ROOT / "logs" / "gate6_ttft_confirm_postrun_guard.json"


def main() -> None:
    assert os.environ.get("GATE6_TTFT_EXPERIMENT") != "1", \
        "guard must run against a backend started WITHOUT GATE6_TTFT_EXPERIMENT"
    with httpx.Client() as client:
        login = client.post(f"{R.BASE}/auth/login",
                            json={"username": R.QA_USER, "password": R.PASSWORD})
        assert login.status_code == 200, f"login failed: {login.status_code}"
        courses = client.get(f"{R.BASE}/courses").json()["courses"]
        by_code = {c["code"]: c["id"] for c in courses}
        q = {"id": "POSTRUN-GUARD", "type": "probe", "answerable": True,
             "question": "只回复两个字：可用"}
        rec = R.run_one(client, "B", q, by_code["DS2026"], "ttftc-postrun")
    rt = (rec.get("tokens") or {}).get("reasoning_tokens")
    doc = {
        "checked_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "server_started_without_GATE6_TTFT_EXPERIMENT": True,
        "guard_process_env_has_experiment_switch": False,
        "header_sent": "X-Gate6-Thinking: off",
        "message_id": rec.get("message_id"),
        "status": rec.get("status"),
        "reasoning_tokens": rt,
        "reasoning_tokens_field_present": (rec.get("tokens") or {}).get(
            "reasoning_tokens_field_present"),
        "header_ignored_thinking_still_on": bool(rt) and rt > 0,
        "conclusion": ("运行态已恢复默认 thinking-on；实验头在无进程开关时被忽略，未改 .env"
                       if rt and rt > 0 else "实验头在无进程开关时未被忽略，需排查"),
        "not_part_of_50_questions": True,
        "api_key_or_password_in_evidence": False,
    }
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(doc, ensure_ascii=False, indent=2))
    assert doc["header_ignored_thinking_still_on"], "experiment header NOT ignored on plain backend"


if __name__ == "__main__":
    main()
