"""Gate 4: keep the showcase student's history clean after real E2E reruns.

The browser E2E asserts that `gate2_demo` still has exactly 3 non-duplicate
showcase conversations (ids 12/17/20, kept from Gate 3). Re-running the real
HTTP E2E creates fresh test conversations under that account; this script
removes ONLY those extra conversations (and their dependent rows), and writes
an honest before/after report. Evidence JSON files are immutable snapshots and
are never rewritten.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from sqlalchemy import bindparam, text  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import build_engine  # noqa: E402
from app.dotenv import load_dotenv  # noqa: E402

KEEP = (12, 17, 20)
USERNAME = "gate2_demo"
OUT = ROOT / "logs" / "gate4_demo_history_cleanup.json"


def conversations(conn) -> list[dict]:
    rows = conn.execute(text("""
        SELECT v.id, v.title FROM conversations v
          JOIN students s ON s.id=v.student_id
         WHERE s.username=:u ORDER BY v.id
    """), {"u": USERNAME}).mappings().all()
    return [dict(r) for r in rows]


def main() -> None:
    load_dotenv()
    settings = Settings.from_env()
    engine = build_engine(settings)
    report: dict = {"username": USERNAME, "kept_conversation_ids": list(KEEP),
                    "deleted_rows": {}}
    with engine.begin() as conn:
        before = conversations(conn)
        report["before"] = {"count": len(before), "conversations": before}
        victims = [r["id"] for r in before if r["id"] not in KEEP]
        report["deleted_conversation_count"] = len(victims)
        report["deleted_conversation_ids"] = victims
        if victims:
            p = {"ids": tuple(victims)}
            # Deferrable circular FKs (chat_turns <-> messages) allow this order
            # inside one transaction; nothing is committed half-deleted.
            for label, sql in (
                ("feedback", "DELETE FROM feedback WHERE message_id IN "
                             "(SELECT id FROM messages WHERE conversation_id IN :ids)"),
                ("message_sources", "DELETE FROM message_sources WHERE message_id IN "
                                    "(SELECT id FROM messages WHERE conversation_id IN :ids)"),
                ("chat_turns", "DELETE FROM chat_turns WHERE conversation_id IN :ids"),
                ("messages", "DELETE FROM messages WHERE conversation_id IN :ids"),
                ("conversations", "DELETE FROM conversations WHERE id IN :ids"),
            ):
                stmt = text(sql).bindparams(bindparam("ids", expanding=True))
                report["deleted_rows"][label] = conn.execute(stmt, p).rowcount
        report["after"] = {"count": len(conversations(conn)),
                           "conversations": conversations(conn)}
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"deleted_conversations": report["deleted_conversation_count"],
                      "deleted_rows": report["deleted_rows"],
                      "after": report["after"]}, ensure_ascii=False))
    assert report["after"]["count"] == 3, "showcase history must contain 3 conversations"
    assert [r["id"] for r in report["after"]["conversations"]] == list(KEEP)


if __name__ == "__main__":
    main()
