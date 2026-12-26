"""Gate 2 second-review regression tests (P1-1..P1-4 and "other issues").

These tests FAIL on the previous behaviour:
  P1-1  no retrieval_question/rewrite_mode/reason in the persisted snapshot;
        prompt forbade generating an example when the deck had no ready-made one
  P1-2  conversations.updated_at only moved on the first title write
  P1-3  GET /conversations/{id} did not read feedback back
  P1-4  TXT sources advertised a /file#page=None PDF link
  other docs disabled; DB guard failure mislabelled EMBEDDING_SPACE_MISMATCH

Only fake SQL recorders and stub providers are used here. Real model/HTTP
evidence is collected separately in logs/gate2_http_e2e.log etc.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

import test_gate2_review_fixes as fixes  # noqa: E402  (reuse the SQL recorders)
from fastapi.testclient import TestClient  # noqa: E402

from app.api import state  # noqa: E402
from app.api.auth import current_student  # noqa: E402
from app.api.errors import chat_http_status  # noqa: E402
from app.api.main import app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.providers.base import ProviderError  # noqa: E402
from app.providers.registry import ProbeReport, check_current_versions  # noqa: E402
from app.rag import chat  # noqa: E402
from app.rag.prompt import SYSTEM_PROMPT, build_messages  # noqa: E402
from app.rag.retriever import snapshot_dict  # noqa: E402


def settings(**overrides) -> Settings:
    return fixes.settings(**overrides)


class NoLease:
    """Deterministic lease stand-in for trace tests (P0-B has its own tests)."""

    def __init__(self, *args, **kwargs):
        self.renewals = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def check(self):
        return None


class SeqProvider:
    """First call = rewrite, second = grounded answer (both real-shape results)."""

    def __init__(self, texts: list[str]):
        self.texts = list(texts)
        self.messages: list[list[dict]] = []

    def generate(self, messages, prompt_version):
        self.messages.append(messages)
        return fixes.generation_result(self.texts.pop(0))


class TestP11PromptAndTrace(unittest.TestCase):
    def test_prompt_allows_labelled_example_when_chunks_have_a_definition(self):
        for needle in ("辅助理解示例，不是课件原文", "不得输出 INSUFFICIENT_EVIDENCE",
                       "不得把\"没有现成例子\"当成资料不足", "举例、演练、类比",
                       "INSUFFICIENT_EVIDENCE"):
            self.assertIn(needle, SYSTEM_PROMPT)
        # The refusal rule is now narrow, not "any missing example".
        self.assertIn("完全无法为问题涉及的概念提供任何定义、规则、性质或步骤时", SYSTEM_PROMPT)
        self.assertIn("不得给示例挂引用编号" if "不得给示例挂引用编号" in SYSTEM_PROMPT
                      else "不得挂引用编号", SYSTEM_PROMPT)

    def test_followup_intent_reaches_generation_alongside_the_rewrite(self):
        chunks = [fixes.chunk()]
        messages = build_messages("请举一个三节点二叉树的中序遍历例子。", chunks,
                                  original_question="举一个三节点的例子")
        self.assertEqual(messages[0]["content"], SYSTEM_PROMPT)
        user = messages[1]["content"]
        self.assertIn("学生原始追问：举一个三节点的例子", user)
        self.assertIn("问题：请举一个三节点二叉树的中序遍历例子。", user)
        self.assertIn(chunks[0].content, user)
        self.assertNotIn(chunks[0].content, messages[0]["content"])
        self.assertIn("<<<CHUNK_1_BEGIN>>>", user)

    def test_snapshot_persists_rewrite_topk_reason_model_and_time(self):
        s = settings()
        trace = {"original_question": "举一个三节点的例子",
                 "retrieval_question": "请举一个三节点二叉树的中序遍历例子。",
                 "rewrite_mode": "model_rewrite", "reason": "answered_with_valid_citations",
                 "raw_model_answer": "依据 [1]\n辅助理解示例，不是课件原文：...",
                 "recorded_at": "2026-12-24T08:00:00+00:00",
                 "generation_provider": "openai_compatible",
                 "generation_model": "qwen3.8-flash",
                 "generation_usage": {"total_tokens": 10},
                 "prompt_version": "grounded-v2",
                 "EMBEDDING_API_KEY": "must-never-be-persisted"}
        snap = snapshot_dict([fixes.chunk()], s, trace=trace, latency={"total_ms": 12.0})
        for key in ("retrieval_question", "rewrite_mode", "reason", "raw_model_answer",
                    "recorded_at", "generation_model", "generation_usage", "prompt_version"):
            self.assertEqual(snap[key], trace[key])
        self.assertEqual(snap["top_k"], s.top_k)
        self.assertEqual(snap["candidates"][0]["chunk_id"], fixes.chunk().chunk_id)
        self.assertIn("distance", snap["candidates"][0])
        self.assertEqual(snap["latency_ms"], {"total_ms": 12.0})
        self.assertNotIn("EMBEDDING_API_KEY", snap)
        self.assertNotIn("API_KEY", json.dumps(snap))

    def test_ask_persists_the_full_trace_on_completed_turn(self):
        s = settings()
        conn = fixes.FakeConn(fixes.default_handler)

        def history_handler(sql, params, c):
            if "SELECT role, content FROM messages" in sql:
                return fixes.Result(all_rows=[{"role": "assistant",
                                               "content": "中序遍历是左-根-右 [1]"}])
            return fixes.default_handler(sql, params, c)

        conn.handler = history_handler
        provider = SeqProvider(["请举一个三节点二叉树的中序遍历例子。",
                               "依据 [1]。\n辅助理解示例，不是课件原文：1,2,3"])
        with patch.object(chat, "check_current_versions", return_value=fixes.OkGuard()), \
             patch.object(chat, "build_provider",
                          return_value=fixes.StubEmbeddingProvider(fixes.embedding_result(s, response_model="model-a"))), \
             patch.object(chat, "build_generation_provider", return_value=provider), \
             patch.object(chat, "retrieve", return_value=[fixes.chunk()]), \
             patch.object(chat, "TurnLease", NoLease):
            out = chat.ask(fixes.FakeEngine(conn), s, course_code="DS2026",
                           question="举一个三节点的例子")
        self.assertEqual(out["status"], "completed")
        writes = [(sql, p) for sql, p in conn.matching("UPDATE messages SET content=:a")]
        self.assertEqual(len(writes), 1)
        snap = json.loads(writes[0][1]["snap"])
        self.assertEqual(snap["rewrite_mode"], "model_rewrite")
        self.assertEqual(snap["retrieval_question"], "请举一个三节点二叉树的中序遍历例子。")
        self.assertEqual(snap["original_question"], "举一个三节点的例子")
        self.assertEqual(snap["reason"], "answered_with_valid_citations")
        self.assertIn("辅助理解示例，不是课件原文", snap["raw_model_answer"])
        self.assertEqual(len(snap["candidates"]), 1)
        self.assertEqual(snap["top_k"], s.top_k)
        self.assertEqual(snap["generation_model"], "chat-a")
        self.assertIn("recorded_at", snap)
        self.assertIn("total_ms", snap["latency_ms"])
        # The generation prompt saw BOTH the rewrite and the real student intent.
        self.assertIn("学生原始追问：举一个三节点的例子",
                      provider.messages[-1][1]["content"])
        self.assertEqual(out["diagnostics"]["rewrite_mode"], "model_rewrite")

    def test_ask_persists_partial_trace_when_generation_fails(self):
        s = settings()
        conn = fixes.FakeConn(fixes.default_handler)

        class Boom:
            def generate(self, messages, prompt_version):
                raise ProviderError("chat call failed")

        with patch.object(chat, "check_current_versions", return_value=fixes.OkGuard()), \
             patch.object(chat, "build_provider",
                          return_value=fixes.StubEmbeddingProvider(fixes.embedding_result(s, response_model="model-a"))), \
             patch.object(chat, "build_generation_provider", return_value=Boom()), \
             patch.object(chat, "retrieve", return_value=[fixes.chunk()]), \
             patch.object(chat, "TurnLease", NoLease):
            out = chat.ask(fixes.FakeEngine(conn), s, course_code="DS2026",
                           question="中序遍历是什么？")
        self.assertEqual(out["code"], "GENERATION_FAILED")
        writes = [(sql, p) for sql, p in conn.matching("UPDATE messages SET status='failed'")]
        self.assertEqual(len(writes), 1)
        snap = json.loads(writes[0][1]["snap"])
        self.assertEqual(snap["rewrite_mode"], "no_history_noop")
        self.assertEqual(snap["retrieval_question"], "中序遍历是什么？")
        self.assertEqual(snap["reason"], "exception:GENERATION_FAILED")
        self.assertEqual(len(snap["candidates"]), 1)


class TestP12UpdatedAt(unittest.TestCase):
    def test_bootstrap_and_finalize_touch_the_conversation(self):
        s = settings()
        conn = fixes.FakeConn(fixes.default_handler)
        with patch.object(chat, "TurnLease", NoLease), \
             patch.object(chat, "check_current_versions", return_value=fixes.OkGuard()), \
             patch.object(chat, "build_provider"), patch.object(chat, "retrieve"):
            chat.ask(fixes.FakeEngine(conn), s, course_code="DS2026",
                     question="中序遍历是什么？")
        self.assertTrue(conn.matching(
            "UPDATE conversations SET updated_at=now() WHERE id=:i AND student_id=:s"))
        self.assertTrue(conn.matching("UPDATE conversations c SET updated_at=now()"))
        # The ownership of the touching turn is part of the UPDATE's WHERE clause.
        sql = conn.matching("UPDATE conversations c SET updated_at=now()")[0][0]
        self.assertIn("t.owner=:o", sql)

    def test_replay_does_not_touch_the_conversation(self):
        s = settings()
        conn = fixes.FakeConn(fixes.default_handler)
        engine = fixes.FakeEngine(conn)
        calls = {"insert": 0}

        def handler(sql, params, c):
            if "INSERT INTO chat_turns" in sql:
                calls["insert"] += 1
                return fixes.Result(scalar=21 if calls["insert"] == 1 else None)
            if "SELECT * FROM chat_turns" in sql:
                return fixes.Result(one={"id": 21, "status": "completed",
                                        "assistant_message_id": 32,
                                        "user_message_id": 31,
                                        "conversation_id": 11})
            if "SELECT content, status FROM messages" in sql:
                return fixes.Result(one={"content": "答案 [1]", "status": "completed"})
            if "FROM message_sources" in sql:
                return fixes.Result(all_rows=[])
            return fixes.default_handler(sql, params, c)

        conn.handler = handler
        with patch.object(chat, "check_current_versions", return_value=fixes.OkGuard()), \
             patch.object(chat, "build_provider"), patch.object(chat, "retrieve"), \
             patch.object(chat, "TurnLease", NoLease):
            first = chat.ask(engine, s, course_code="DS2026", question="q",
                             client_request_id="same-id")
            conn.calls.clear()
            replay = chat.ask(engine, s, course_code="DS2026", question="q",
                              client_request_id="same-id")
        self.assertTrue(first["ok"] or "status" in first)
        self.assertTrue(replay.get("replayed"), replay)
        self.assertFalse(conn.matching("UPDATE conversations SET updated_at=now() WHERE id=:i AND student_id=:s"))
        self.assertFalse(conn.matching("UPDATE conversations c SET updated_at=now()"))


class Result:
    def __init__(self, *, first=None, one=None, rows=None, scalar=None, rowcount=1):
        self._first, self._one, self._rows, self._scalar = first, one, rows or [], scalar
        self.rowcount = rowcount

    def mappings(self):
        return self

    def first(self):
        return self._first

    def one(self):
        return self._one

    def all(self):
        return self._rows

    def scalar(self):
        return self._scalar

    def scalar_one(self):
        return self._scalar


class Conn:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[tuple[str, dict]] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def execute(self, sql, params=None):
        sql = str(sql)
        self.calls.append((sql, params or {}))
        return self.handler(sql, params or {})

    def connect(self):
        return self

    def begin(self):
        return self


class WithClient(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, fixes.ENV, clear=True)
        self.env.start()
        self.client = TestClient(app)
        app.dependency_overrides[current_student] = lambda: {"student_id": 1,
                                                             "username": "student-a",
                                                             "display_name": "a"}

    def tearDown(self):
        app.dependency_overrides.clear()
        state.configure()
        self.env.stop()


class TestP13FeedbackReadback(WithClient):
    def _handler(self, *, student_id=1, conv=True, feedback="unresolved"):
        def handler(sql, params):
            if "SELECT c.id, c.course_id" in sql:
                if not conv or params.get("s") != student_id:
                    return Result(first=None)
                return Result(first={"id": 9, "course_id": 1, "course_code": "DS2026",
                                     "course_name": "数据结构", "title": "中序遍历是什么？",
                                     "title_source": "first_question", "created_at": None,
                                     "updated_at": None})
            if "SELECT m.id, m.turn_id" in sql:
                self.assertEqual(params["s"], student_id)
                return Result(rows=[
                    {"id": 19, "turn_id": 12, "role": "user", "content": "中序遍历是什么？",
                     "status": "completed", "created_at": None, "feedback_type": None},
                    {"id": 20, "turn_id": 12, "role": "assistant", "content": "答案 [1]",
                     "status": "completed", "created_at": None, "feedback_type": feedback},
                ])
            if "FROM message_sources" in sql:
                return Result(rows=[])
            return Result()
        return handler

    def test_history_returns_this_students_feedback(self):
        state.configure(settings=settings(), engine=Conn(self._handler()))
        r = self.client.get("/conversations/9")
        self.assertEqual(r.status_code, 200)
        messages = r.json()["messages"]
        self.assertEqual(messages[1]["feedback_type"], "unresolved")
        self.assertIsNone(messages[0]["feedback_type"])
        self.assertEqual(r.json()["turns"][0]["assistant"]["feedback_type"], "unresolved")

    def test_cross_student_history_is_404(self):
        state.configure(settings=settings(), engine=Conn(self._handler(student_id=1)))
        app.dependency_overrides[current_student] = lambda: {"student_id": 2,
                                                             "username": "student-b",
                                                             "display_name": "b"}
        r = self.client.get("/conversations/9")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "NOT_FOUND")


class TestP14SourceFormat(WithClient):
    def _source_row(self, suffix, *, page_start=None, snippet="原文片段：中序遍历是左-根-右"):
        return {"source_id": 26, "message_id": 20, "citation_index": 1, "chunk_id": 171,
                "document_version_id": 1, "document_id": 2, "version_no": 1,
                "source_filename": "notes" + suffix, "page_start": page_start,
                "page_end": page_start, "snippet": snippet,
                "storage_path": str(self.tmp / ("notes" + suffix)),
                "storage_available": True, "version_filename": "notes" + suffix}

    def setUp(self):
        super().setUp()
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        (self.tmp / "notes.txt").write_text("中序遍历是左子树、根节点、右子树。", encoding="utf-8")
        (self.tmp / "notes.pdf").write_bytes(b"%PDF-1.4 fake bytes for contract test")

    def tearDown(self):
        super().tearDown()
        self._tmpdir.cleanup()

    def _configure(self, row):
        def handler(sql, params):
            if "FROM message_sources ms" in sql:
                self.assertEqual(params["s"], 1)
                return Result(first=row)
            return Result()
        state.configure(settings=settings(), engine=Conn(handler))

    def test_txt_snippet_available_but_no_pdf_link(self):
        self._configure(self._source_row(".txt"))
        r = self.client.get("/sources/26")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        src = body["source"]
        self.assertTrue(body["ok"])
        self.assertTrue(src["source_available"])
        self.assertEqual(src["source_format"], "txt")
        self.assertIn("中序遍历", src["snippet"])
        self.assertFalse(src["pdf_available"])
        self.assertIsNone(src["pdf_page"])
        self.assertIsNone(src["pdf_url"])
        self.assertIsNone(src["page_start"])
        f = self.client.get("/sources/26/file")
        self.assertEqual(f.status_code, 404, "TXT must not be served as a PDF")

    def test_pdf_keeps_a_real_page_link(self):
        self._configure(self._source_row(".pdf", page_start=137))
        r = self.client.get("/sources/26")
        self.assertEqual(r.status_code, 200)
        src = r.json()["source"]
        self.assertTrue(src["pdf_available"])
        self.assertEqual(src["pdf_page"], 137)
        self.assertEqual(src["pdf_url"], "/sources/26/file#page=137")
        self.assertEqual(src["source_format"], "pdf")

    def test_pdf_without_page_has_no_doomed_none_link(self):
        self._configure(self._source_row(".pdf", page_start=None))
        src = self.client.get("/sources/26").json()["source"]
        self.assertTrue(src["source_available"])
        self.assertFalse(src["pdf_available"])
        self.assertIsNone(src["pdf_url"])

    def test_missing_file_disables_both(self):
        row = self._source_row(".txt")
        row["storage_path"] = str(self.tmp / "gone.txt")
        self._configure(row)
        body = self.client.get("/sources/26").json()
        self.assertFalse(body["ok"])
        self.assertFalse(body["source"]["source_available"])
        self.assertFalse(body["source"]["pdf_available"])


class TestOtherIssues(unittest.TestCase):
    def test_fastapi_docs_are_available(self):
        client = TestClient(app)
        r = client.get("/openapi.json")
        self.assertEqual(r.status_code, 200)
        paths = r.json()["paths"]
        for path in ("/chat", "/feedback", "/conversations/{conversation_id}",
                     "/sources/{source_id}"):
            self.assertIn(path, paths)
        self.assertEqual(client.get("/docs").status_code, 200)
        self.assertEqual(client.get("/redoc").status_code, 200)

    def test_db_guard_failure_keeps_its_own_code(self):
        class DeadEngine:
            def connect(self):
                raise OSError("database is down")

        report = check_current_versions(settings(), DeadEngine())
        self.assertFalse(report.ok)
        self.assertEqual(report.code, "DB_UNAVAILABLE")
        conn = fixes.FakeConn(fixes.default_handler)
        with patch.object(chat, "check_current_versions", return_value=report):
            out = chat.ask(fixes.FakeEngine(conn), settings(), course_code="DS2026",
                           question="中序遍历是什么？")
        self.assertEqual(out["code"], "DB_UNAVAILABLE")
        self.assertNotEqual(out["code"], "EMBEDDING_SPACE_MISMATCH")
        self.assertEqual(out["error_kind"], "config")
        self.assertEqual(chat_http_status(out), 503)
        self.assertFalse(conn.matching("INSERT INTO chat_turns"),
                         "no turn is written when the version guard fails")

    def test_prompt_version_was_bumped_for_the_changed_prompt(self):
        import re
        source = (ROOT / "backend/app/rag/prompt.py").read_text(encoding="utf-8")
        self.assertIn("学生要求举例", source)
        # Gate 4: prompt bumps again (grounded-v3); assert the env files and the
        # code default stay in sync with each other instead of freezing one name.
        config = (ROOT / "backend/app/config.py").read_text(encoding="utf-8")
        default = re.search(r'prompt_version:\s*str\s*=\s*"([^"]+)"', config).group(1)
        self.assertNotEqual(default, "grounded-v1", "prompt changed -> version must bump")
        for path in (".env", ".env.example"):
            text = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn(f"PROMPT_VERSION={default}", text)
        probe = ProbeReport(False, "DB_UNAVAILABLE", "db down")
        self.assertEqual(probe.code, "DB_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
