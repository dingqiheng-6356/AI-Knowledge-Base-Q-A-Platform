"""Gate 1 close-out tests: real .env loading + 0002 idempotency-key alignment.

These are unit/contract tests. They do NOT connect to PostgreSQL and do NOT
produce RAG evidence; the real DB verification is recorded separately in
``logs/gate1_0002_verify.log``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from app.dotenv import find_dotenv, load_dotenv, parse_dotenv  # noqa: E402

MIGRATIONS = BACKEND / "alembic" / "versions"
CONFIG_KEYS = re.compile(r"^(DATABASE_URL|EMBEDDING|CHUNK|LEASE|MAX_ATTEMPTS|TURN_|GENERATION_|INGEST_DIR|DOC_STORAGE_DIR|POSTGRES_)")


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestDotenvLoader(unittest.TestCase):
    def test_real_env_provider_is_a_standalone_valid_line(self):
        """Catches the original bug: EMBEDDING_PROVIDER glued to a comment line."""
        path = find_dotenv()
        self.assertIsNotNone(path, "expected a .env in the workspace tree")
        values, skipped = parse_dotenv(path)
        self.assertEqual(values["EMBEDDING_PROVIDER"], "openai_compatible")
        self.assertEqual(values["EMBEDDING_MODEL"], "text-embedding-v4")
        self.assertEqual(values["EMBEDDING_DIM"], "1024")
        self.assertIn("EMBEDDING_API_KEY", values)
        self.assertLessEqual(len(skipped), 1,
                             "at most one descriptive line without '=' may be skipped")
        for line in skipped:
            self.assertNotIn("=", line)

    def test_load_dotenv_respects_shell_precedence_and_never_exposes_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "DOTENV_UNIT_KEY=from-file\nDOTENV_OTHER=2\n"
                "# 阿里云百炼\nEmbedding；Workspace ID 与 API Key 需在本机填写\n",
                encoding="utf-8")
            with patch.dict(os.environ, {"DOTENV_UNIT_KEY": "from-shell"}):
                info = load_dotenv(env_file)
                self.assertEqual(os.environ["DOTENV_UNIT_KEY"], "from-shell")
                self.assertEqual(os.environ["DOTENV_OTHER"], "2")
                del os.environ["DOTENV_OTHER"]
        self.assertTrue(info["loaded"])
        self.assertEqual(info["keys"], ["DOTENV_OTHER"])
        self.assertEqual(info["already_set"], ["DOTENV_UNIT_KEY"])
        self.assertEqual(len(info["skipped_lines"]), 1)
        self.assertNotIn("from-file", json.dumps(info))
        self.assertNotIn("2", json.dumps(info["keys"]))

    def test_settings_load_from_real_env_without_shell_overrides_or_cwd_dependency(self):
        """Clean env, different CWD: Settings must still come from the real .env."""
        clean = {k: v for k, v in os.environ.items() if not CONFIG_KEYS.match(k)}
        clean["PYTHONPATH"] = str(BACKEND)
        code = ("from app.dotenv import load_dotenv; load_dotenv(); "
                "from app.config import Settings; s=Settings.from_env(); "
                "print(s.embedding_provider, s.embedding_dim, s.chunk_size, s.chunk_overlap, s.space_id)")
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run([sys.executable, "-c", code], cwd=tmp, env=clean,
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr[-800:])
        provider, dim, size, overlap, space_id = proc.stdout.strip().split()
        self.assertEqual(provider, "openai_compatible")
        self.assertEqual([dim, size, overlap], ["1024", "800", "120"])
        self.assertEqual(len(space_id), 32)


class TestMigration0002(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load_module("migration_0002", MIGRATIONS / "0002_import_idempotency_key.py")

    def test_0001_is_untouched_and_0002_revises_it(self):
        src_0001 = (MIGRATIONS / "0001_initial.py").read_text(encoding="utf-8")
        self.assertIn('sa.UniqueConstraint("document_id", "content_sha256", "chunker_version", "embedding_space_id",',
                      src_0001)
        self.assertIn('name="uq_dv_import_idempotency"', src_0001)
        self.assertEqual(self.mod.revision, "0002_import_idempotency_key")
        self.assertEqual(self.mod.down_revision, "0001_initial")

    def test_0002_columns_match_importer_lookup_exactly(self):
        """The regression that caused this migration: query had 6 columns, DB had 4."""
        importer = (BACKEND / "app" / "ingest" / "importer.py").read_text(encoding="utf-8")
        match = re.search(r"WHERE document_id=:d AND content_sha256=:sha AND (.*?)\"\s*\)",
                          importer, re.S)
        self.assertIsNotNone(match, "importer idempotency lookup not found")
        query = "WHERE document_id=:d AND content_sha256=:sha AND " + match.group(1)
        cols = tuple(re.findall(r"(\w+)=:", query))
        self.assertEqual(cols, self.mod.IDEMPOTENCY_COLUMNS)
        self.assertEqual(cols, ("document_id", "content_sha256", "chunker_version",
                                "chunk_size", "chunk_overlap", "embedding_space_id"))
        # The DB key is strictly more specific than the original one.
        self.assertTrue(set(self.mod.OLD_COLUMNS) < set(self.mod.IDEMPOTENCY_COLUMNS))

    def test_upgrade_drops_old_constraint_and_creates_six_column_key(self):
        with patch.object(self.mod.op, "drop_constraint") as drop, \
             patch.object(self.mod.op, "create_unique_constraint") as create:
            self.mod.upgrade()
        drop.assert_called_once_with("uq_dv_import_idempotency", "document_versions", type_="unique")
        create.assert_called_once_with("uq_dv_import_idempotency", "document_versions",
                                      list(self.mod.IDEMPOTENCY_COLUMNS))
        with patch.object(self.mod.op, "drop_constraint") as drop, \
             patch.object(self.mod.op, "create_unique_constraint") as create:
            self.mod.downgrade()
        create.assert_called_once_with("uq_dv_import_idempotency", "document_versions",
                                      list(self.mod.OLD_COLUMNS))

    def test_offline_sql_at_head_contains_the_drop_and_new_constraint(self):
        if importlib.util.find_spec("alembic") is None:
            self.skipTest("alembic not installed")
        env = dict(os.environ)
        env.update({"PYTHONPATH": str(BACKEND), "EMBEDDING_DIM": "1024",
                    "DATABASE_URL": "postgresql+psycopg://u:p@127.0.0.1:5432/db"})
        proc = subprocess.run(
            [sys.executable, "-m", "alembic", "-c", str(BACKEND / "alembic.ini"),
             "upgrade", "head", "--sql"], cwd=str(ROOT), env=env,
            capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1000:])
        sql = proc.stdout
        self.assertIn("-- Running upgrade 0001_initial -> 0002_import_idempotency_key", sql)
        self.assertIn("ALTER TABLE document_versions DROP CONSTRAINT uq_dv_import_idempotency;", sql)
        self.assertIn(
            "ALTER TABLE document_versions ADD CONSTRAINT uq_dv_import_idempotency "
            "UNIQUE (document_id, content_sha256, chunker_version, chunk_size, "
            "chunk_overlap, embedding_space_id);", sql)
        self.assertIn("VECTOR(1024)", sql)


if __name__ == "__main__":
    unittest.main(verbosity=2)
