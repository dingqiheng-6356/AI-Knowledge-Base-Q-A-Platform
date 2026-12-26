"""§6 routes: login, ownership-scoped resources, /chat, /sources, /feedback.

Every conversation / message / source / feedback query carries
student_id = :current (from the verified JWT); a miss is 404, never 403.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text

from app.api.auth import current_student, issue_token
from app.api.errors import (ApiError, chat_error_body, chat_http_status,
                            chat_success_body, error_body)
from app.api.schemas import (ChatRequest, CreateConversationRequest,
                             FeedbackRequest, LoginRequest)
from app.api.state import auth_config, get_engine, get_settings
from app.rag.chat import _sources, ask

router = APIRouter()
PARSE_LIMITATIONS = "首版仅支持文字型 PDF / TXT；扫描件、图表与公式可能无法提取，TXT 无物理页码。"


def _dict(row) -> dict:
    out = {}
    for k, v in dict(row).items():
        out[k] = v.isoformat() if hasattr(v, "isoformat") else v
    return out


@router.get("/healthz")
def healthz():
    return {"status": "ok", "gate": 2}


@router.post("/auth/login")
def login(body: LoginRequest):
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError, VerificationError
    with get_engine().connect() as conn:
        row = conn.execute(text("""
            SELECT id, username, display_name, password_hash, is_active
              FROM students WHERE username=:u
        """), {"u": body.username}).mappings().first()
    if row is None or not row["is_active"]:
        raise ApiError(401, "UNAUTHENTICATED", "invalid credentials")
    try:
        ok = PasswordHasher().verify(row["password_hash"], body.password)
    except (VerifyMismatchError, VerificationError, ValueError):
        ok = False
    if not ok:
        raise ApiError(401, "UNAUTHENTICATED", "invalid credentials")
    cfg = auth_config()
    token = issue_token(row["id"], row["username"])
    response = JSONResponse({"ok": True, "username": row["username"],
                             "display_name": row["display_name"]})
    response.set_cookie(cfg["cookie_name"], token, httponly=True,
                        secure=cfg["secure"], samesite="lax",
                        max_age=cfg["ttl"], path="/")
    return response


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


@router.post("/chat")
def chat(body: ChatRequest, student: dict = Depends(current_student)):
    settings = get_settings()
    engine = get_engine()
    with engine.connect() as conn:
        conv = conn.execute(text("""
            SELECT 1 FROM conversations WHERE id=:i AND student_id=:s AND course_id=:c
        """), {"i": body.conversation_id, "s": student["student_id"],
               "c": body.course_id}).scalar()
    if not conv:
        raise ApiError(404, "NOT_FOUND", "course/conversation mismatch or not found")
    result = ask(engine, settings, student_id=student["student_id"],
                 course_id=body.course_id, conversation_id=body.conversation_id,
                 question=body.question, client_request_id=body.client_request_id)
    status_code = chat_http_status(result)
    if status_code == 200:
        return JSONResponse(status_code=200, content=chat_success_body(result))
    return JSONResponse(status_code=status_code, content=chat_error_body(result))


def _owned_source(conn, source_id: int, student_id: int) -> dict:
    """Single ownership chain used by both /sources and its controlled file."""
    row = conn.execute(text("""
        SELECT ms.id AS source_id, ms.message_id, ms.citation_index, ms.chunk_id,
               ms.document_version_id, ms.document_id, ms.version_no,
               ms.source_filename, ms.page_start, ms.page_end, ms.snippet,
               dv.storage_path, dv.storage_available, dv.source_filename AS version_filename
          FROM message_sources ms
          JOIN messages m          ON m.id=ms.message_id
          JOIN conversations c    ON c.id=m.conversation_id
          JOIN document_versions dv ON dv.id=ms.document_version_id
         WHERE ms.id=:i AND c.student_id=:s AND m.role='assistant'
    """), {"i": source_id, "s": student_id}).mappings().first()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "source not found")
    return _dict(row)


@router.get("/sources/{source_id}")
def get_source(source_id: int, student: dict = Depends(current_student)):
    with get_engine().connect() as conn:
        src = _owned_source(conn, source_id, student["student_id"])
    path = Path(src["storage_path"]) if src.get("storage_path") else None
    file_exists = bool(path and path.is_file() and src.get("storage_available", True))
    source_format = (path.suffix.lower().lstrip(".") if path else "") or "unknown"
    # P1-4: "the citation source is readable" and "a PDF can be opened" are
    # two different facts. TXT keeps its snippet, but has no physical page and
    # no /file endpoint content, so no doomed #page=None link is returned.
    source_available = bool(file_exists and src.get("snippet"))
    pdf_available = bool(source_available and source_format == "pdf"
                         and src["page_start"] is not None)
    pdf_page = src["page_start"] if pdf_available else None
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
