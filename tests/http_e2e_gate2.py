"""Real HTTP end-to-end evidence for the Gate 2 FastAPI backend (2nd review).

Runs against a real uvicorn process, real PostgreSQL/pgvector, real
text-embedding-v4 and real qwen3.8-flash. Streams one JSON record per step to
logs/gate2_http_e2e.log and writes the summary to logs/gate2_http_evidence.json.
Never prints a password, API key, JWT or cookie value.

Second-review fixes exercised here:
  P1-1  follow-ups MUST return status=completed with valid sources (not just 200);
        three real qwen3.8-flash follow-up runs are recorded
  P1-2  conversations.updated_at advances and the conversation moves to the top
  P1-3  feedback survives a fresh login and is visible on the assistant message
  P1-4  a real TXT citation keeps its snippet but has no PDF link/page
  other  FastAPI docs available; weak assertions replaced with business results
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.dotenv import find_dotenv, parse_dotenv  # noqa: E402

BASE = "http://127.0.0.1:8000"
values, _ = parse_dotenv(find_dotenv())
PASSWORD = values["DEMO_STUDENT_PASSWORD"]
LOG = ROOT / "logs" / "gate2_http_e2e.log"
OUT = ROOT / "logs" / "gate2_http_evidence.json"
RECORDS: list[dict] = []
ASSERTIONS: list[str] = []


def record(step: str, response: httpx.Response | None = None, **fields):
    item = {"step": step}
    if response is not None:
        item.update({"method": response.request.method, "path": response.request.url.path,
                     "status": response.status_code})
        try:
            body = response.json()
        except ValueError:
            body = {}
        item["body_keys"] = sorted(body.keys())
        item["code"] = body.get("code")
        item["status_field"] = body.get("status")
    item.update(fields)
    RECORDS.append(item)
    print(json.dumps(item, ensure_ascii=False), flush=True)
    return item


def expect(condition: bool, label: str):
    if not condition:
        raise AssertionError(f"HTTP evidence assertion failed: {label}")
    ASSERTIONS.append(label)
    record("assertion", label=label, passed=True)


def rid() -> str:
    return "http-" + uuid.uuid4().hex[:12]


def new_conversation(client, course_id: int, *, purpose: str = "main") -> int:
    r = client.post("/conversations", json={"course_id": course_id})
    record("create_conversation", r, conversation_id=r.json().get("conversation_id"),
           purpose=purpose)
    expect(r.status_code == 200 and r.json().get("title_source") == "placeholder",
           "POST /conversations returns a placeholder-titled conversation")
    return r.json()["conversation_id"]


def chat(client, course_id: int, conv_id: int, question: str, *, label: str,
         request_id: str | None = None) -> tuple[httpx.Response, dict, float]:
    request_id = request_id or rid()
    t0 = time.perf_counter()
    r = client.post("/chat", json={"course_id": course_id, "conversation_id": conv_id,
                                   "question": question, "client_request_id": request_id})
    ms = round((time.perf_counter() - t0) * 1000, 2)
    body = r.json()
    record(label, r, question=question, client_request_id=request_id, answer=body.get("answer"),
           sources=body.get("sources"), message_id=body.get("message_id"),
           turn_id=body.get("turn_id"), latency_ms=ms, status_field=body.get("status"))
    return r, body, ms


def conversation_map(client) -> dict[int, dict]:
    r = client.get("/conversations")
    items = r.json().get("conversations", [])
    record("list_conversations", r, count=len(items),
           order=[c["id"] for c in items[:4]],
           updated_at={c["id"]: c["updated_at"] for c in items[:4]})
    return {c["id"]: c for c in items}


def main() -> None:
    client = httpx.Client(base_url=BASE, timeout=180)
    other = httpx.Client(base_url=BASE, timeout=180)
    q1 = "中序遍历是什么？"
    q2 = "举一个三节点的例子"
    txt_q = "TXT 资料能跳转到 PDF 的某一页吗？"
    no_answer = "这门课期末考试的题型、分值分布和补考安排是什么？"

    r = client.get("/healthz")
    record("healthz", r)
    expect(r.status_code == 200 and r.json().get("gate") == 2, "healthz 200 gate=2")

    r = client.get("/courses")
    record("courses_before_login", r)
    expect(r.status_code == 401 and r.json()["code"] == "UNAUTHENTICATED", "401 unauthenticated")

    r = client.post("/auth/login", json={"username": "gate2_demo", "password": "wrong-password"})
    record("login_wrong_password", r)
    expect(r.status_code == 401 and r.json()["code"] == "UNAUTHENTICATED",
           "401 wrong password with error code")

    r = client.post("/auth/login", json={"username": "gate2_demo", "password": PASSWORD})
    set_cookie = r.headers.get("set-cookie", "")
    cookie_flags = {"httponly": "httponly" in set_cookie.lower(),
                    "samesite_lax": "samesite=lax" in set_cookie.lower(),
                    "path_root": "path=/" in set_cookie.lower(),
                    "secure": "secure" in set_cookie.lower(),
                    "has_value": bool(set_cookie.split("=", 1)[-1].split(";")[0].strip())}
    record("login", r, set_cookie_flags=cookie_flags,
           response_body_keys=sorted(r.json().keys()))
    expect(r.status_code == 200 and cookie_flags["httponly"] and cookie_flags["samesite_lax"]
           and cookie_flags["path_root"] and login_body_is_safe(r),
           "login sets HttpOnly + SameSite=Lax cookie, body has no token")

    r = client.get("/auth/me")
    record("auth_me", r, student=r.json())
    expect(r.status_code == 200 and r.json()["username"] == "gate2_demo"
           and isinstance(r.json().get("student_id"), int), "auth/me derives student from token")

    r = client.get("/courses")
    courses = r.json().get("courses", [])
    record("courses", r, courses=[{"id": c["id"], "code": c["code"], "name": c["name"]} for c in courses])
    expect(r.status_code == 200 and any(c["code"] == "DS2026" for c in courses), "GET /courses")
    course_id = next(c["id"] for c in courses if c["code"] == "DS2026")
    # Gate 4: test-only TXT/excerpt material lives in the isolated course so
    # the demo course contains only real course material + the demo scope PDF.
    test_course_id = next((c["id"] for c in courses if c["code"] == "DS2026_TEST"),
                          course_id)

    r = client.get(f"/courses/{course_id}/documents")
    docs = r.json().get("documents", [])
    record("course_documents", r, course=r.json().get("course"),
           documents=docs, parse_limitations=r.json().get("parse_limitations"))
    expect(r.status_code == 200 and len(docs) >= 2 and r.json().get("parse_limitations"),
           "GET /courses/{id}/documents lists current ready versions + limitations")

    # ---- FastAPI interface docs (other issues) ----
    r = client.get("/openapi.json")
    spec = r.json() if r.status_code == 200 else {}
    record("openapi_json", r, documented_paths=sorted(spec.get("paths", {}).keys()))
    expect(r.status_code == 200 and all(p in spec.get("paths", {}) for p in
           ("/chat", "/feedback", "/conversations/{conversation_id}", "/sources/{source_id}")),
           "openapi.json documents the frozen routes")
    r = client.get("/docs")
    record("docs", r)
    expect(r.status_code == 200 and "swagger" in r.text.lower(), "GET /docs serves Swagger UI")

    # ---- main conversation ----
    conv_id = new_conversation(client, course_id)
    initial = conversation_map(client)
    expect(conv_id in initial and initial[conv_id]["title_source"] == "placeholder",
           "new conversation appears in GET /conversations")
    t1 = initial[conv_id]["updated_at"]

    rid1 = rid()
    r, first, q1_ms = chat(client, course_id, conv_id, q1, label="chat_q1", request_id=rid1)
    expect(r.status_code == 200 and first.get("status") == "completed"
           and "[1]" in (first.get("answer") or ""), "chat q1 completed with real citations")
    expect(bool(first.get("sources")) and all("source_id" in s and "chunk_id" in s
                                             for s in first["sources"]),
           "chat q1 sources have source_id and chunk_id")
    message_id = first["message_id"]

    r = client.post("/chat", json={"course_id": course_id, "conversation_id": conv_id,
                                   "question": q1, "client_request_id": rid1})
    replay = r.json()
    record("chat_q1_replay", r, identical_to_first=(replay == first),
           message_id=replay.get("message_id"), sources=replay.get("sources"),
           client_request_id=rid1)
    expect(r.status_code == 200 and replay == first, "terminal replay is field-identical")

    source_id = first["sources"][0]["source_id"]
    r = client.get(f"/sources/{source_id}")
    src = r.json().get("source", {})
    record("get_source", r, source_id=source_id, page_start=src.get("page_start"),
           page_end=src.get("page_end"), pdf_page=src.get("pdf_page"),
           pdf_url=src.get("pdf_url"), source_filename=src.get("source_filename"),
           snippet_preview=(src.get("snippet") or "")[:120],
           pdf_available=src.get("pdf_available"),
           source_available=src.get("source_available"), source_format=src.get("source_format"))
    expect(r.status_code == 200 and r.json().get("ok") is True and src.get("snippet"),
           "GET /sources/{id} returns the real snippet")
    expect(src.get("pdf_available") is True and src.get("source_format") == "pdf"
           and src.get("page_start") is not None
           and src.get("pdf_page") == src.get("page_start")
           and src.get("pdf_url", "").endswith(f"#page={src.get('pdf_page')}"),
           "PDF citation has a real page and a usable pdf_url")

    pdf_path = src["pdf_url"].split("#")[0]
    r = client.get(pdf_path)
    pdf_bytes = len(r.content)
    record("source_pdf_file", r, content_type=r.headers.get("content-type"),
           content_length=r.headers.get("content-length"), pdf_bytes=pdf_bytes,
           pdf_magic=(r.content[:5] == b"%PDF-") if r.content else False)
    expect(r.status_code == 200 and r.content[:5] == b"%PDF-"
           and "application/pdf" in (r.headers.get("content-type") or "") and pdf_bytes > 1000,
           "controlled PDF file is readable with a real PDF body")

    # ---- P1-2: a newer conversation must be overtaken by the active one ----
    distractor = new_conversation(client, course_id)
    before = conversation_map(client)
    order_before = [c["id"] for c in before.values()]
    expect(list(before)[0] == distractor, "a newer conversation is listed first before the follow-up")

    # ---- P1-1: the real same-conversation follow-up MUST complete with sources ----
    r, second, q2_ms = chat(client, course_id, conv_id, q2, label="chat_q2_followup",
                            request_id=rid())
    expect(r.status_code == 200 and second.get("status") == "completed",
           "follow-up in the same conversation returns status=completed (not just 200)")
    expect(bool(second.get("sources")) and all("source_id" in s and "chunk_id" in s
                                               for s in second["sources"]),
           "follow-up returns non-empty valid sources")
    expect(bool(second.get("answer")) and "[1]" in second["answer"],
           "follow-up answer contains real citation markers")
    after = conversation_map(client)
    t2 = after[conv_id]["updated_at"]
    record("updated_at_check", first_updated_at=t1, after_followup_updated_at=t2,
           order_before=order_before[:4], order_after=list(after)[:4])
    expect(t2 > t1, "conversations.updated_at increases after the second turn")
    expect(list(after)[0] == conv_id, "active conversation moves back to the top of the list")

    r = client.get(f"/conversations/{conv_id}")
    hist = r.json()
    record("get_conversation", r, conversation=hist.get("conversation"),
           message_count=len(hist.get("messages", [])), turn_count=len(hist.get("turns", [])),
           sources_in_history=[len(m.get("sources", [])) for m in hist.get("messages", [])],
           feedback_in_history=[m.get("feedback_type") for m in hist.get("messages", [])])
    expect(r.status_code == 200 and len(hist.get("turns", [])) == 2
           and len(hist.get("messages", [])) == 4,
           "GET /conversations/{id} assembles two complete turns / four messages")
    expect(all("feedback_type" in m for m in hist["messages"]),
           "every history message exposes feedback_type")

    # ---- P1-3: feedback readback after refresh / fresh login ----
    r = client.post("/feedback", json={"message_id": message_id, "type": "helpful"})
    record("feedback_helpful", r, body_keys=sorted(r.json().keys()))
    expect(r.status_code == 200 and r.json().get("type") == "helpful",
           "POST /feedback helpful returns the stored type")
    r = client.post("/feedback", json={"message_id": message_id, "type": "unresolved"})
    record("feedback_upsert", r, feedback_type=r.json().get("type"))
    expect(r.status_code == 200 and r.json().get("type") == "unresolved", "feedback upsert")
    r = client.post("/feedback", json={"message_id": message_id, "type": "bad-value"})
    record("feedback_invalid_type", r)
    expect(r.status_code == 400 and r.json().get("code") == "INVALID_ARGUMENT",
           "invalid feedback.type -> 400 INVALID_ARGUMENT")

    r = client.get(f"/conversations/{conv_id}")
    before_relogin = r.json()
    expect(r.status_code == 200 and before_relogin["messages"][1]["feedback_type"] == "unresolved",
           "feedback is readable immediately after submit")
    r = client.post("/auth/logout")
    record("logout_before_relogin", r)
    expect(r.status_code == 200 and r.json().get("ok") is True
           and "set-cookie" in r.headers, "logout before fresh login clears the cookie")
    r = client.post("/auth/login", json={"username": "gate2_demo", "password": PASSWORD})
    record("login_for_feedback_readback", r)
    expect(r.status_code == 200 and r.json().get("username") == "gate2_demo"
           and "httponly" in r.headers.get("set-cookie", "").lower(),
           "fresh login for feedback readback reissues an HttpOnly cookie")
    r = client.get(f"/conversations/{conv_id}")
    refreshed = r.json()
    record("feedback_readback_after_relogin", r,
           feedback_in_history=[m.get("feedback_type") for m in refreshed.get("messages", [])])
    expect(r.status_code == 200 and refreshed["messages"][1]["feedback_type"] == "unresolved"
           and refreshed["turns"][0]["assistant"]["feedback_type"] == "unresolved",
           "feedback survives refresh / re-login on the assistant message")

    # ---- P1-4: real TXT citation chain ----
    txt_conv = new_conversation(client, test_course_id)
    r, txt_ans, txt_ms = chat(client, test_course_id, txt_conv, txt_q, label="chat_txt_question",
                              request_id=rid())
    expect(r.status_code == 200 and txt_ans.get("status") == "completed"
           and bool(txt_ans.get("sources")), "TXT question returns a completed cited answer")
    txt_sources = [s for s in txt_ans["sources"]
                   if str(s.get("source_filename", "")).lower().endswith(".txt")]
    record("txt_source_selection", sources=txt_sources)
    expect(bool(txt_sources), "the real answer cites the imported TXT document")
    txt_source_id = txt_sources[0]["source_id"]
    r = client.get(f"/sources/{txt_source_id}")
    tsrc = r.json().get("source", {})
    record("get_txt_source", r, source_id=txt_source_id,
           source_filename=tsrc.get("source_filename"), source_format=tsrc.get("source_format"),
           source_available=tsrc.get("source_available"), pdf_available=tsrc.get("pdf_available"),
           pdf_url=tsrc.get("pdf_url"), pdf_page=tsrc.get("pdf_page"),
           page_start=tsrc.get("page_start"), snippet_preview=(tsrc.get("snippet") or "")[:160])
    expect(r.status_code == 200 and r.json().get("ok") is True
           and tsrc.get("source_available") is True
           and len(tsrc.get("snippet") or "") > 20,
           "TXT citation still returns the real original snippet")
    expect(tsrc.get("pdf_available") is False and tsrc.get("pdf_url") is None
           and tsrc.get("pdf_page") is None and tsrc.get("page_start") is None
           and tsrc.get("source_format") == "txt",
           "TXT citation has pdf_available=false, pdf_url=null, pdf_page=null")
    r = client.get(f"/sources/{txt_source_id}/file")
    record("txt_source_file_404", r)
    expect(r.status_code == 404, "TXT /file endpoint is a controlled 404, not a broken PDF link")

    # ---- two more real follow-up runs (P1-1 stability evidence) ----
    runs = [{"question": q2, "answer": second.get("answer"),
             "status": second.get("status"), "sources": second.get("sources"),
             "latency_ms": q2_ms, "conversation_id": conv_id}]
    for n in (2, 3):
        run_conv = new_conversation(client, course_id)
        r1, a1, ms1 = chat(client, course_id, run_conv, q1, label=f"chat_stability_{n}_q1")
        expect(r1.status_code == 200 and a1.get("status") == "completed",
               f"stability run {n}: q1 completed")
        r2, a2, ms2 = chat(client, course_id, run_conv, q2, label=f"chat_stability_{n}_q2")
        expect(r2.status_code == 200 and a2.get("status") == "completed"
               and bool(a2.get("sources")),
               f"stability run {n}: same-conversation follow-up completed with sources")
        runs.append({"question": q2, "answer": a2.get("answer"), "status": a2.get("status"),
                     "sources": a2.get("sources"), "latency_ms": ms2,
                     "conversation_id": run_conv, "prior_answer": a1.get("answer")})

    # ---- near-scope no-answer in a fresh conversation ----
    fresh_id = new_conversation(client, course_id)
    r, noans, _ = chat(client, course_id, fresh_id, no_answer,
                       label="chat_near_scope_no_answer")
    expect(r.status_code == 200 and noans.get("status") == "insufficient_evidence"
           and noans.get("sources") == []
           and noans.get("answer") == "当前课程资料不足以回答这个问题",
           "near-scope no-answer returns fixed insufficient_evidence text")

    # ---- 404 ownership isolation (a second, real, pre-provisioned student) ----
    r = other.post("/auth/login", json={"username": "gate2_other", "password": PASSWORD})
    record("login_other_student", r, username=r.json().get("username"))
    expect(r.status_code == 200 and r.json().get("username") == "gate2_other"
           and "httponly" in r.headers.get("set-cookie", "").lower(),
           "second student can log in with an HttpOnly cookie")
    for label, fn in (
        ("other_get_conversation", lambda: other.get(f"/conversations/{conv_id}")),
        ("other_get_source", lambda: other.get(f"/sources/{source_id}")),
        ("other_get_source_file", lambda: other.get(pdf_path)),
        ("other_feedback", lambda: other.post("/feedback", json={"message_id": message_id,
                                                                  "type": "helpful"})),
        ("other_get_txt_source", lambda: other.get(f"/sources/{txt_source_id}")),
    ):
        r = fn()
        record(label, r)
        expect(r.status_code == 404, f"cross-student {label} -> 404")
    r = other.get("/conversations")
    record("other_list_conversations", r, count=len(r.json().get("conversations", [])))
    expect(all(c["id"] != conv_id for c in r.json().get("conversations", [])),
           "student B's conversation list excludes student A's conversation")

    # ---- parameter errors ----
    r = client.post("/chat", json={"course_id": course_id, "conversation_id": conv_id,
                                   "question": "", "client_request_id": "http-empty"})
    record("chat_empty_question", r)
    expect(r.status_code == 422 and r.json().get("code") == "INVALID_ARGUMENT",
           "empty question -> 422 INVALID_ARGUMENT")
    r = client.post("/chat", json={"course_id": course_id, "conversation_id": conv_id,
                                   "question": "长" * 2001, "client_request_id": "http-too-long"})
    record("chat_too_long", r)
    expect(r.status_code == 400 and r.json().get("code") == "QUESTION_TOO_LONG",
           "2001-char question -> 400 QUESTION_TOO_LONG")
    r = client.post("/chat", json={"course_id": course_id + 99999,
                                   "conversation_id": conv_id, "question": q1,
                                   "client_request_id": "http-bad-course"})
    record("chat_course_mismatch", r)
    expect(r.status_code == 404 and r.json().get("code") == "NOT_FOUND",
           "course/conversation mismatch -> 404 NOT_FOUND")

    # ---- concurrent same client_request_id ----
    concurrent_id = "http-concurrent-" + uuid.uuid4().hex[:8]
    payload = {"course_id": course_id, "conversation_id": fresh_id,
               "question": "二叉树的前序遍历顺序是什么？", "client_request_id": concurrent_id}
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post("/chat", json=payload), range(2)))
    bodies = [x.json() for x in responses]
    record("chat_concurrent_same_id", statuses=[x.status_code for x in responses],
           codes=[b.get("code") for b in bodies],
           message_ids=[b.get("message_id") for b in bodies])
    expect(sorted(x.status_code for x in responses) in ([200, 200], [200, 409])
           and len({b.get("message_id") for b in bodies if b.get("message_id")}) <= 1,
           "concurrent same id replays or 409, never a second assistant message")

    r = client.post("/auth/logout")
    record("logout", r)
    expect(r.status_code == 200 and "set-cookie" in r.headers, "logout clears the cookie")
    r = client.get("/auth/me")
    record("auth_me_after_logout", r)
    expect(r.status_code == 401, "logout clears the session")

    summary = {
        "gate": 2,
        "scope": "real FastAPI HTTP end-to-end evidence; no student page, no evaluation metrics",
        "base_url": BASE,
        "steps": len(RECORDS),
        "assertions_passed": len(ASSERTIONS),
        "assertions": ASSERTIONS,
        "login": {"cookie_flags": cookie_flags},
        "docs": {"openapi_paths": sorted(spec.get("paths", {}).keys()), "docs_status": 200},
        "prompt_version": values.get("PROMPT_VERSION"),
        "generation_model": values.get("GENERATION_MODEL"),
        "q1": {"question": q1, "client_request_id": rid1, "http_status": 200,
               "status": first["status"],
               "answer": first["answer"], "message_id": message_id,
               "turn_id": first["turn_id"], "sources": first["sources"], "latency_ms": q1_ms},
        "q1_replay": {"identical_to_first": replay == first},
        "source": {"source_id": source_id, "page_start": src.get("page_start"),
                   "page_end": src.get("page_end"), "pdf_page": src.get("pdf_page"),
                   "pdf_url": src.get("pdf_url"), "filename": src.get("source_filename"),
                   "snippet_preview": (src.get("snippet") or "")[:160],
                   "pdf_bytes": pdf_bytes, "source_format": src.get("source_format")},
        "q2_followup": {"question": q2, "status": second.get("status"),
                        "answer": second.get("answer"), "sources": second.get("sources"),
                        "latency_ms": q2_ms},
        "followup_runs": runs,
        "updated_at": {"conversation_id": conv_id, "before_followup": t1,
                       "after_followup": t2, "increased": t2 > t1,
                       "order_before": order_before[:6], "order_after": list(after)[:6],
                       "moved_to_top": list(after)[0] == conv_id},
        "feedback_readback": {"message_id": message_id, "type": "unresolved",
                              "after_submit": before_relogin["messages"][1]["feedback_type"],
                              "after_relogin": refreshed["messages"][1]["feedback_type"]},
        "txt_source": {"question": txt_q, "status": txt_ans.get("status"),
                       "source_id": txt_source_id, "filename": tsrc.get("source_filename"),
                       "source_available": tsrc.get("source_available"),
                       "pdf_available": tsrc.get("pdf_available"),
                       "pdf_url": tsrc.get("pdf_url"), "pdf_page": tsrc.get("pdf_page"),
                       "page_start": tsrc.get("page_start"),
                       "snippet_preview": (tsrc.get("snippet") or "")[:200],
                       "file_http_status": 404, "latency_ms": txt_ms},
        "near_scope_no_answer": {"question": no_answer, "status": noans.get("status"),
                                 "answer": noans.get("answer"), "sources": noans.get("sources")},
        "conversation_history": {"turns": len(hist.get("turns", [])),
                                 "messages": len(hist.get("messages", []))},
        "cross_student": "all five ownership checks returned 404; B's list excludes A's conversation",
        "records": RECORDS,
        "no_fabrication": "Every field is copied from a real HTTP response against real DB/model; no evaluation scores.",
    }
    OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"SUMMARY: {len(RECORDS)} records, {len(ASSERTIONS)} assertions -> {OUT}", flush=True)


def login_body_is_safe(response: httpx.Response) -> bool:
    """Login body carries no token/cookie value (only flags are ever logged)."""
    body = response.json()
    return "token" not in body and "session" not in body and len(body) <= 4


if __name__ == "__main__":
    main()
