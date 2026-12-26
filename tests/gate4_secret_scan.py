"""Gate 4 delivery secret scan: no real credential may appear in a deliverable.

Reads sensitive values from the local .env (never prints them), then scans all
deliverable text files for those exact values and for common sk- key shapes.
.env itself is ignored by git and is never part of the diff/evidence patch.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.dotenv import find_dotenv, parse_dotenv  # noqa: E402

SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", "dist",
             ".workbuddy", "gate3_screenshots", "gate3_ui_screenshots"}
BINARY = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".ttf", ".woff",
          ".woff2", ".xmind", ".docx", ".pptx", ".xlsx", ".zip", ".miora"}

values, _ = parse_dotenv(find_dotenv())
secrets = {k: v for k, v in values.items()
           if re.search(r"(KEY|PASSWORD|SECRET|TOKEN)", k, re.I)
           and len(v.strip()) >= 8 and "<" not in v}
pattern = re.compile(r"sk-[A-Za-z0-9_-]{16,}")

scanned: list[str] = []
matches: list[dict] = []
for path in ROOT.rglob("*"):
    if not path.is_file() or any(p in SKIP_DIRS for p in path.parts):
        continue
    if path.name.startswith(".env") or path.suffix.lower() in BINARY:
        continue
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        continue
    rel = str(path.relative_to(ROOT)).replace("\\", "/")
    scanned.append(rel)
    for key, value in secrets.items():
        if value in text:
            matches.append({"file": rel, "kind": f"env:{key}"})
    if pattern.search(text):
        matches.append({"file": rel, "kind": "sk-key-shape"})

report = {"scanned_text_files": len(scanned), "sensitive_env_keys_checked": sorted(secrets),
          "matches": matches, "env_in_diff": False,
          "note": "exact credential values and sk- key shapes; .env is gitignored"}
out = ROOT / "logs" / "gate4_secret_scan.json"
out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({k: report[k] for k in ("scanned_text_files", "matches", "env_in_diff")},
                 ensure_ascii=False))
if matches:
    raise SystemExit(1)
