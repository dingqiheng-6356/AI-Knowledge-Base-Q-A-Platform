"""Compare REAL generation token usage between the two rounds.

Reads messages.retrieval_snapshot['generation_usage'] for the message_ids of
both 50-question runs. No estimation, no interpolation; a missing field is
reported as missing rather than guessed.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402

load_dotenv()
engine = create_engine(Settings.from_env().database_url)
FILES = {"topk5": "gate5_baseline_results.json", "topk8": "gate5_topk8_results.json"}


def stat(v):
    if not v:
        return {"n": 0}
    s = sorted(v)
    return {"n": len(s), "mean": round(statistics.mean(s), 2),
            "median": round(statistics.median(s), 2),
            "p95": s[max(0, min(len(s) - 1, int(0.95 * len(s))))],
            "sum": sum(s)}


def main() -> None:
    out = {"basis": "两轮真实 /chat 落库 messages.retrieval_snapshot.generation_usage；无估算、无插补",
           "rounds": {}}
    with engine.connect() as conn:
        for label, name in FILES.items():
            recs = json.loads((ROOT / "logs" / name).read_text(encoding="utf-8"))["records"]
            vals = {"prompt_tokens": [], "completion_tokens": [], "total_tokens": []}
            missing = []
            for r in recs:
                row = conn.execute(text("SELECT retrieval_snapshot FROM messages WHERE id=:m"),
                                   {"m": r["message_id"]}).scalar_one()
                usage = (row or {}).get("generation_usage") or {}
                if not all(k in usage for k in vals):
                    missing.append(r["id"])
                    continue
                for k in vals:
                    vals[k].append(usage[k])
            out["rounds"][label] = {"records": len(recs), "missing_usage_ids": missing,
                                    **{k: stat(v) for k, v in vals.items()}}
    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
        a, b = out["rounds"]["topk5"][k], out["rounds"]["topk8"][k]
        out.setdefault("delta", {})[k] = {
            "mean": round(b["mean"] - a["mean"], 2),
            "sum": b["sum"] - a["sum"],
            "mean_pct": round((b["mean"] / a["mean"] - 1) * 100, 2) if a["mean"] else None}
    (ROOT / "logs" / "gate5_topk_token_usage.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for label, d in out["rounds"].items():
        print(label, {k: d[k]["mean"] for k in ("prompt_tokens", "completion_tokens", "total_tokens")},
              "missing=", d["missing_usage_ids"])
    print("delta", out["delta"])


if __name__ == "__main__":
    main()
