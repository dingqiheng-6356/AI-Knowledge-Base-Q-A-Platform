"""§6 routes: login, ownership-scoped resources, /chat, /sources, /feedback.

Every conversation / message / source / feedback query carries
student_id = :current (from the verified JWT); a miss is 404, never 403.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from sqlalchemy import text

from app.api.auth import current_student, issue_token
from app.api.errors import (ApiError, chat_error_body, chat_http_status,
                            chat_success_body, error_body)
from app.api.schemas import (ChatRequest, CreateConversationRequest,
                             FeedbackRequest, LoginRequest)
from app.api.state import auth_config, get_engine, get_settings
from app.rag.anchor import (AnchorResult, find_anchor, page_for_local_offset,
                            page_hint, page_intervals)
from app.providers.generation import set_experiment_thinking
from app.rag.chat import _sources, ask, ask_stream

router = APIRouter()
PARSE_LIMITATIONS = "首版仅支持文字型 PDF / TXT；扫描件、图表与公式可能无法提取，TXT 无物理页码。"


def _ttft_experiment_thinking(request: Request) -> bool | None:
    """Gate 6 TTFT experiment: opt-in, single-variable vendor thinking switch.

    Honored ONLY when the server process was started with
    GATE6_TTFT_EXPERIMENT=1 (never in .env). No header / any other value means
    None -> payload stays byte-for-byte the current production payload (arm A).
    """
    if os.environ.get("GATE6_TTFT_EXPERIMENT") != "1":
        return None
    if request.headers.get("x-gate6-thinking") == "off":
        return False
    return None


def _dict(row) -> dict:
    out = {}
    for k, v in dict(row).items():
        out[k] = v.isoformat() if hasattr(v, "isoformat") else v
    return out


@router.get("/healthz")
def healthz():
    return {"status": "ok", "gate": 2}


def _verify_student_password(username: str, password: str):
    """Return the active student row when the password matches, else None."""
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError, VerificationError
    with get_engine().connect() as conn:
        row = conn.execute(text("""
            SELECT id, username, display_name, password_hash, is_active
              FROM students WHERE username=:u
        """), {"u": username}).mappings().first()
    if row is None or not row["is_active"]:
        return None
    try:
        ok = PasswordHasher().verify(row["password_hash"], password)
    except (VerifyMismatchError, VerificationError, ValueError):
        ok = False
    return row if ok else None


def _session_response(row) -> JSONResponse:
    cfg = auth_config()
    token = issue_token(row["id"], row["username"])
    response = JSONResponse({"ok": True, "username": row["username"],
                             "display_name": row["display_name"]})
    response.set_cookie(cfg["cookie_name"], token, httponly=True,
                        secure=cfg["secure"], samesite="lax",
                        max_age=cfg["ttl"], path="/")
    return response


@router.post("/auth/login")
def login(body: LoginRequest):
    row = _verify_student_password(body.username, body.password)
    if row is None:
        raise ApiError(401, "UNAUTHENTICATED", "invalid credentials")
    return _session_response(row)


@router.post("/auth/demo-login")
def demo_login():
    """Enter the showcase student without showing an account/password UI.

    Credentials stay on the server: the demo password comes from the local
    .env (DEMO_STUDENT_PASSWORD), never from the browser or the response. The
    issued session is the same signed HttpOnly cookie as /auth/login, so all
    resource endpoints keep requiring a verified token.
    """
    auth_config()  # ensures .env is loaded before reading demo variables
    username = os.environ.get("DEMO_STUDENT_USERNAME", "gate2_demo").strip() or "gate2_demo"
    password = os.environ.get("DEMO_STUDENT_PASSWORD", "")
    if not password:
        raise ApiError(503, "DEMO_LOGIN_UNAVAILABLE", "demo session is not configured")
    row = _verify_student_password(username, password)
    if row is None:
        raise ApiError(503, "DEMO_LOGIN_UNAVAILABLE", "demo session is not configured")
    return _session_response(row)


@router.post("/auth/logout")
def logout():
    cfg = auth_config()
    response = JSONResponse({"ok": True})
    response.delete_cookie(cfg["cookie_name"], path="/", samesite="lax")
    return response


@router.get("/auth/me")
def me(student: dict = Depends(current_student)):
    return {"ok": True, **student}


@router.get("/courses")
def courses(student: dict = Depends(current_student)):
    with get_engine().connect() as conn:
        rows = conn.execute(text("""
            SELECT id, code, name, description FROM courses
             WHERE is_open=true ORDER BY id
        """)).mappings().all()
    return {"courses": [_dict(r) for r in rows]}


@router.get("/courses/{course_id}/documents")
def course_documents(course_id: int, student: dict = Depends(current_student)):
    with get_engine().connect() as conn:
        opened = conn.execute(text("SELECT id, code, name FROM courses WHERE id=:c AND is_open=true"),
                              {"c": course_id}).mappings().first()
        if opened is None:
            raise ApiError(404, "NOT_FOUND", "course not found")
        rows = conn.execute(text("""
            SELECT d.name, dv.version_no, dv.source_filename, dv.id AS version_id
              FROM documents d JOIN document_versions dv ON dv.document_id=d.id
             WHERE d.course_id=:c AND dv.is_current=true AND dv.status='ready'
             ORDER BY d.name
        """), {"c": course_id}).mappings().all()
    return {"course": _dict(opened), "documents": [_dict(r) for r in rows],
            "parse_limitations": PARSE_LIMITATIONS}


@router.post("/conversations")
def create_conversation(body: CreateConversationRequest,
                        student: dict = Depends(current_student)):
    with get_engine().begin() as conn:
        opened = conn.execute(text("SELECT 1 FROM courses WHERE id=:c AND is_open=true"),
                              {"c": body.course_id}).scalar()
        if not opened:
            raise ApiError(404, "NOT_FOUND", "course not found")
        cid = conn.execute(text("""
            INSERT INTO conversations (student_id, course_id) VALUES (:s, :c) RETURNING id
        """), {"s": student["student_id"], "c": body.course_id}).scalar_one()
    return {"ok": True, "conversation_id": cid, "title": "新对话",
            "title_source": "placeholder"}


@router.get("/conversations")
def list_conversations(student: dict = Depends(current_student)):
    with get_engine().connect() as conn:
        rows = conn.execute(text("""
            SELECT c.id, c.course_id, co.code AS course_code, co.name AS course_name,
                   c.title, c.title_source, c.created_at, c.updated_at
              FROM conversations c JOIN courses co ON co.id=c.course_id
             WHERE c.student_id=:s ORDER BY c.updated_at DESC, c.id DESC
        """), {"s": student["student_id"]}).mappings().all()
    return {"conversations": [_dict(r) for r in rows]}


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: int, student: dict = Depends(current_student)):
    with get_engine().connect() as conn:
        conv = conn.execute(text("""
            SELECT c.id, c.course_id, co.code AS course_code, co.name AS course_name,
                   c.title, c.title_source, c.created_at, c.updated_at
              FROM conversations c JOIN courses co ON co.id=c.course_id
             WHERE c.id=:i AND c.student_id=:s
        """), {"i": conversation_id, "s": student["student_id"]}).mappings().first()
        if conv is None:
            raise ApiError(404, "NOT_FOUND", "conversation not found")
        # P1-3: read back THIS student's feedback with the history, so a
        # refresh (or a fresh login) still shows the submitted state.
        rows = conn.execute(text("""
            SELECT m.id, m.turn_id, m.role, m.content, m.status, m.created_at,
                   f.type AS feedback_type
              FROM messages m
              LEFT JOIN feedback f
                ON f.message_id=m.id AND f.student_id=:s
             WHERE m.conversation_id=:c ORDER BY m.id
        """), {"c": conversation_id, "s": student["student_id"]}).mappings().all()
        messages = []
        for row in rows:
            item = _dict(row)
            item["feedback_type"] = item.get("feedback_type") if row["role"] == "assistant" else None
            item["sources"] = (_sources(conn, row["id"], row["content"])
                               if row["role"] == "assistant" else [])
            messages.append(item)
        # §6.2: assemble pairs by turn_id, never re-run retrieval.
        by_turn: dict[int, dict] = {}
        for item in messages:
            turn = by_turn.setdefault(item["turn_id"], {"turn_id": item["turn_id"]})
            turn[item["role"]] = item
        turns = [by_turn[k] for k in sorted(by_turn)]
    return {"conversation": _dict(conv), "messages": messages, "turns": turns}


def _check_chat_scope(body: ChatRequest, student: dict) -> None:
    """Same ownership check for /chat and /chat/stream (§6.1/§6.4)."""
    with get_engine().connect() as conn:
        conv = conn.execute(text("""
            SELECT 1 FROM conversations WHERE id=:i AND student_id=:s AND course_id=:c
        """), {"i": body.conversation_id, "s": student["student_id"],
               "c": body.course_id}).scalar()
    if not conv:
        raise ApiError(404, "NOT_FOUND", "course/conversation mismatch or not found")


@router.post("/chat")
def chat(body: ChatRequest, student: dict = Depends(current_student)):
    settings = get_settings()
    engine = get_engine()
    _check_chat_scope(body, student)
    result = ask(engine, settings, student_id=student["student_id"],
                 course_id=body.course_id, conversation_id=body.conversation_id,
                 question=body.question, client_request_id=body.client_request_id)
    status_code = chat_http_status(result)
    if status_code == 200:
        return JSONResponse(status_code=200, content=chat_success_body(result))
    return JSONResponse(status_code=status_code, content=chat_error_body(result))


@router.post("/chat/stream")
async def chat_stream(body: ChatRequest, request: Request,
                      student: dict = Depends(current_student)):
    """Gate 6 A2: real NDJSON streaming turn (POST /chat stays untouched).

    Events: meta / stage / delta / final / error. delta is sanitized upstream
    (allowed [n] only, no INSUFFICIENT_EVIDENCE marker). The final answer and
    message_sources are written only after generation + citation validation.
    """
    settings = get_settings()
    engine = get_engine()
    _check_chat_scope(body, student)
    set_experiment_thinking(_ttft_experiment_thinking(request))

    # Detect a real client disconnect while a sync generator is consumed in the
    # threadpool: on disconnect, close the turn generator in that SAME thread so
    # ask_stream's finally writes a retryable failed turn instead of leaving a
    # stale pending lease (or writing a completed answer nobody received).
    disconnected = threading.Event()

    async def watch_disconnect():
        while not disconnected.is_set():
            if await request.is_disconnected():
                disconnected.set()
                return
            await asyncio.sleep(0.25)

    watcher = asyncio.create_task(watch_disconnect())

    def events():
        gen = ask_stream(engine, settings, student_id=student["student_id"],
                         course_id=body.course_id,
                         conversation_id=body.conversation_id,
                         question=body.question,
                         client_request_id=body.client_request_id,
                         stream=True)
        try:
            for event in gen:
                if disconnected.is_set():
                    gen.close()   # same thread -> GeneratorExit -> _fail (retryable)
                    return
                name, data = event["event"], event["data"]
                if name == "final":
                    payload = chat_success_body(data)
                    latency = (data.get("diagnostics") or {}).get("latency_ms") or {}
                    out = {"event": "final", "data": payload,
                           "metrics": {k: latency[k] for k in
                                       ("ttft_ms", "total_ms", "generation_ms",
                                        "stream_deltas", "stream_deltas_forwarded",
                                        "lease_renewals", "stream_marker_suppressed")
                                       if k in latency}}
                elif name == "error":
                    out = {"event": "error", "data": chat_error_body(data),
                           "http_equivalent": chat_http_status(data)}
                else:
                    out = event
                yield json.dumps(out, ensure_ascii=False) + "\n"
        finally:
            gen.close()

    def cleanup():
        watcher.cancel()
        # Background tasks run in a different Context than the endpoint, so a
        # Token.reset() would raise ValueError and kill the response. The
        # endpoint's own context is per-request (no leak); clear defensively.
        set_experiment_thinking(None)

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"},
                             background=BackgroundTask(cleanup))


def _owned_source(conn, source_id: int, student_id: int) -> dict:
    """Single ownership chain used by both /sources and its controlled file."""
    row = conn.execute(text("""
        SELECT ms.id AS source_id, ms.message_id, ms.citation_index, ms.chunk_id,
               ms.document_version_id, ms.document_id, ms.version_no,
               ms.source_filename, ms.page_start, ms.page_end, ms.snippet,
               ms.anchor_text, ms.anchor_page, ms.anchor_char_start,
               ms.anchor_char_end, ms.anchor_status,
               m.content AS answer, ck.char_start AS chunk_char_start,
               dv.storage_path, dv.storage_available, dv.source_filename AS version_filename
          FROM message_sources ms
          JOIN messages m          ON m.id=ms.message_id
          JOIN conversations c    ON c.id=m.conversation_id
          JOIN document_versions dv ON dv.id=ms.document_version_id
          JOIN chunks ck           ON ck.id=ms.chunk_id
         WHERE ms.id=:i AND c.student_id=:s AND m.role='assistant'
    """), {"i": source_id, "s": student_id}).mappings().first()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "source not found")
    return _dict(row)


ANCHOR_KEYS = ("anchor_text", "anchor_page", "anchor_char_start",
               "anchor_char_end", "anchor_status")


def _anchor_for_source(conn, src: dict, source_format: str) -> dict:
    """Gate 6 A1: saved anchor, or an honest on-the-fly anchor for old rows.

    Old messages (including the frozen v3 baseline) have NULL anchor columns.
    They are recomputed from the REAL saved answer + snippet + PDF page map and
    persisted once. A failure is an explicit fallback: whole snippet + page
    range hint, never a blank panel and never an invented highlight/page.
    """
    def pack(result: AnchorResult, hint: str) -> dict:
        out = result.as_columns()
        out["page_hint"] = hint
        return out

    def fallback(reason: str = "legacy_or_unmatched") -> dict:
        return pack(AnchorResult("fallback", None, None, None, None, reason=reason),
                    page_hint(src["page_start"], src["page_end"]))

    status = src.get("anchor_status")
    if status == "matched" and src.get("anchor_page") and src.get("anchor_text"):
        page = src["anchor_page"]
        hint = (f"已定位到物理第 {page} 页的对应原文；"
                + page_hint(src["page_start"], src["page_end"]))
        return pack(AnchorResult(status="matched", anchor_text=src["anchor_text"],
                                 anchor_char_start=src["anchor_char_start"],
                                 anchor_char_end=src["anchor_char_end"],
                                 anchor_page=page, reason="saved_anchor"), hint)
    if status == "fallback":
        return fallback("saved_fallback")

    result = find_anchor(src.get("answer") or "", src.get("snippet") or "",
                         src["citation_index"])
    if result.status == "matched" and source_format == "pdf" and src.get("storage_path"):
        intervals = page_intervals(str(src["storage_path"]))
        page = page_for_local_offset(intervals, src.get("chunk_char_start"),
                                     result.anchor_char_start)
        if page is not None:
            matched = AnchorResult("matched", result.anchor_text,
                                   result.anchor_char_start, result.anchor_char_end,
                                   page, result.score, "dynamic_anchor")
            cols = matched.as_columns()
            conn.execute(text("""
                UPDATE message_sources
                   SET anchor_text=:at, anchor_page=:ap, anchor_char_start=:acs,
                       anchor_char_end=:ace, anchor_status='matched'
                 WHERE id=:i AND anchor_status IS NULL
            """), {"at": cols["anchor_text"], "ap": cols["anchor_page"],
                   "acs": cols["anchor_char_start"], "ace": cols["anchor_char_end"],
                   "i": src["source_id"]})
            hint = (f"已定位到物理第 {page} 页的对应原文；"
                    + page_hint(src["page_start"], src["page_end"]))
            return pack(matched, hint)
    conn.execute(text("""
        UPDATE message_sources SET anchor_status='fallback'
         WHERE id=:i AND anchor_status IS NULL
    """), {"i": src["source_id"]})
    return fallback("dynamic_match_failed")


@router.get("/sources/{source_id}")
def get_source(source_id: int, student: dict = Depends(current_student)):
    with get_engine().begin() as conn:
        src = _owned_source(conn, source_id, student["student_id"])
        path = Path(src["storage_path"]) if src.get("storage_path") else None
        source_format = (path.suffix.lower().lstrip(".") if path else "") or "unknown"
        anchor = _anchor_for_source(conn, src, source_format)
    file_exists = bool(path and path.is_file() and src.get("storage_available", True))
    # P1-4: "the citation source is readable" and "a PDF can be opened" are
    # two different facts. TXT keeps its snippet, but has no physical page and
    # no /file endpoint content, so no doomed #page=None link is returned.
    source_available = bool(file_exists and src.get("snippet"))
    pdf_available = bool(source_available and source_format == "pdf"
                         and src["page_start"] is not None)
    # Gate 6 A1: the PDF opens at the ANCHOR page, not at the chunk's first page.
    pdf_page = (anchor["anchor_page"] if anchor["anchor_status"] == "matched"
                and anchor["anchor_page"] is not None else src["page_start"]) \
        if pdf_available else None
    payload = {k: src[k] for k in (
        "source_id", "message_id", "citation_index", "chunk_id", "document_version_id",
        "document_id", "version_no", "source_filename", "page_start", "page_end", "snippet")}
    payload.update({
        "source_available": source_available,
        "source_format": source_format,
        "pdf_available": pdf_available,
        "pdf_page": pdf_page,
        "pdf_url": f"/sources/{source_id}/file#page={pdf_page}" if pdf_available else None,
        "message": ("来源不可用" if not source_available
                    else "ok" if pdf_available else "原文片段可用，此来源无 PDF 原文（TXT）"),
        "parse_limitations": PARSE_LIMITATIONS,
        **anchor,
    })
    return {"ok": source_available, "source": payload}


@router.get("/sources/{source_id}/file")
def source_file(source_id: int, student: dict = Depends(current_student)):
    """Controlled PDF read for the citation's OWN version (never the latest file)."""
    with get_engine().connect() as conn:
        src = _owned_source(conn, source_id, student["student_id"])
    path = Path(src["storage_path"]) if src.get("storage_path") else None
    if not path or not path.is_file() or not src.get("storage_available", True):
        raise ApiError(404, "NOT_FOUND", "来源不可用")
    if path.suffix.lower() != ".pdf":
        raise ApiError(404, "NOT_FOUND", "来源不可用（无 PDF 原文）")
    return FileResponse(path, media_type="application/pdf",
                        content_disposition_type="inline", filename=src["source_filename"])


@router.post("/feedback")
def feedback(body: FeedbackRequest, student: dict = Depends(current_student)):
    kind = body.feedback_type()
    with get_engine().begin() as conn:
        owned = conn.execute(text("""
            SELECT 1 FROM messages m JOIN conversations c ON c.id=m.conversation_id
             WHERE m.id=:m AND c.student_id=:s AND m.role='assistant'
        """), {"m": body.message_id, "s": student["student_id"]}).scalar()
        if not owned:
            raise ApiError(404, "NOT_FOUND", "message not found")
        conn.execute(text("""
            INSERT INTO feedback (message_id, student_id, type)
            VALUES (:m, :s, :t)
            ON CONFLICT (message_id, student_id)
            DO UPDATE SET type=EXCLUDED.type, updated_at=now()
        """), {"m": body.message_id, "s": student["student_id"], "t": kind})
    return {"ok": True, "message_id": body.message_id, "type": kind}
