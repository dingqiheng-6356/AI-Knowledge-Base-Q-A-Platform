"""Gate 4 real RAG A/B evidence (no mocks, no fabricated metrics).

Runs against the REAL uvicorn + PostgreSQL/pgvector + text-embedding-v4 +
qwen3.8-flash stack. Two phases:

  --phase before : DS2026 has only the original course material (plus its
                   duplicate excerpt / test TXT). Exam-scope questions MUST
                   be refused with the fixed text and sources=[].
  --phase after  : the labelled 3-page demo scope PDF is ready/current in
                   DS2026. The scope question MUST be answered from that PDF
                   (page 3), while an unsupported question still gets refused,
                   and the v2-labelled-example follow-up still completes.

Evidence: logs/gate4_before_evidence.json / logs/gate4_after_evidence.json,
plus logs/gate4_ab_evidence.json (merged A/B comparison). Passwords, API keys,
cookies and JWTs are never printed or persisted.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.dotenv import find_dotenv, parse_dotenv  # noqa: E402

BASE = "http://127.0.0.1:8000"
FIXED_INSUFFICIENT = "当前课程资料不足以回答这个问题"
VALUES, _ = parse_dotenv(find_dotenv())
QA_USER = VALUES.get("GATE3_QA_USERNAME", "gate3_ui_qa")
PASSWORD = VALUES["GATE3_QA_PASSWORD"]
DEMO_PDF = "数据结构期末复习范围_演示用.pdf"
TEST_COURSE = "DS2026_TEST"

SCOPE_QUESTIONS = [
    "期末复习重点是什么？",
    "老师说的重点有哪些？",
    "哪些章节不考？",
    "考试范围是哪几章？",
    "期末会考哪些排序算法？",
]
NO_ANSWER_QUESTION = "这门课期末考试的题型、分值分布和补考安排是什么？"
BASE_QUESTION = "中序遍历是什么？"
EXAMPLE_FOLLOWUP = "举一个三节点的例子"
SCOPE_AFTER_QUESTION = "我们这门课期末需要掌握哪些排序算法？"

RECORDS: list[dict] = []
ASSERTIONS: list[str] = []
FAILURES: list[str] = []


def record(step: str, **fields):
    item = {"step": step, **fields}
    RECORDS.append(item)
    print(json.dumps(item, ensure_ascii=False), flush=True)
    return item


def expect(ok: bool, label: str):
    if ok:
        ASSERTIONS.append(label)
        record("assertion", label=label, passed=True)
    else:
        FAILURES.append(label)
        record("assertion_failed", label=label, passed=False)


def rid() -> str:
    return "gate4-" + uuid.uuid4().hex[:12]


def new_conversation(client: httpx.Client, course_id: int, purpose: str) -> int:
    r = client.post("/conversations", json={"course_id": course_id})
    assert r.status_code == 200 and r.json().get("conversation_id"), r.text
    return r.json()["conversation_id"]


def ask(client: httpx.Client, course_id: int, conv_id: int, question: str,
        *, label: str, purpose: str) -> dict:
    request_id = rid()
    t0 = time.perf_counter()
    r = client.post("/chat", json={"course_id": course_id, "conversation_id": conv_id,
                                   "question": question, "client_request_id": request_id})
    body = r.json()
    out = {"http_status": r.status_code, "status": body.get("status"),
           "answer": body.get("answer"), "sources": body.get("sources"),
           "message_id": body.get("message_id"), "turn_id": body.get("turn_id"),
           "conversation_id": conv_id, "client_request_id": request_id,
           "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
    record(label, question=question, purpose=purpose, **out)
    return out


def db_trace(message_id: int | None) -> dict:
    """Read back the real persisted prompt version / decision reason / Top K."""
    if not message_id:
        return {}
    from sqlalchemy import text
    from app.config import Settings
    from app.db import build_engine
    from app.dotenv import load_dotenv
    load_dotenv()
    s = Settings.from_env()
    with build_engine(s).connect() as conn:
        row = conn.execute(text("""
            SELECT prompt_version, status, retrieval_snapshot
              FROM messages WHERE id=:m AND role='assistant'
        """), {"m": message_id}).mappings().first()
    if row is None:
        return {}
    snap = row["retrieval_snapshot"] or {}
    return {"prompt_version": row["prompt_version"], "message_status": row["status"],
            "reason": snap.get("reason"), "raw_model_answer": snap.get("raw_model_answer"),
            "retrieval_question": snap.get("retrieval_question"),
            "rewrite_mode": snap.get("rewrite_mode"),
            "top5": [{"id": c.get("id"), "source_filename": c.get("source_filename"),
                      "page_start": c.get("page_start"),
                      "snippet_preview": c.get("snippet_preview")}
                     for c in (snap.get("candidates") or [])]}


def refused(out: dict, label: str) -> None:
    expect(out["http_status"] == 200 and out["status"] == "insufficient_evidence",
           f"{label}: status=insufficient_evidence")
    expect(out["answer"] == FIXED_INSUFFICIENT, f"{label}: 固定拒答文案")
    expect(out["sources"] == [], f"{label}: sources=[]")
    trace = db_trace(out["message_id"])
    record("db_trace", purpose=label, message_id=out["message_id"], **trace)
    expect(trace.get("prompt_version") == "grounded-v3", f"{label}: 落库 prompt_version=grounded-v3")
    expect(trace.get("reason") in ("model_insufficient_evidence_marker",
                                   "empty_candidates", "no_valid_citation_after_cleanup"),
           f"{label}: 落库 reason 为真实拒答分支")
    raw = trace.get("raw_model_answer") or ""
    expect("INSUFFICIENT_EVIDENCE" in raw, f"{label}: 模型原始输出确为拒答标记")
    expect(not any(mark in raw for mark in ("\n1. ", "\n- ", "复习关注点", "可整理为")),
           f"{label}: 未先拒答后仍列一份推断的复习清单")


def completed(out: dict, label: str) -> None:
    expect(out["http_status"] == 200 and out["status"] == "completed",
           f"{label}: status=completed")
    expect(bool(out["sources"]), f"{label}: sources 非空")
    expect(bool(out["answer"]) and "[1]" in out["answer"], f"{label}: 回答带真实引用编号")
    trace = db_trace(out["message_id"])
    record("db_trace", purpose=label, message_id=out["message_id"], **trace)
    expect(trace.get("prompt_version") == "grounded-v3", f"{label}: 落库 prompt_version=grounded-v3")
    expect(trace.get("reason") == "answered_with_valid_citations",
           f"{label}: 落库 reason=answered_with_valid_citations")


def source_detail(client: httpx.Client, source_id: int) -> dict:
    r = client.get(f"/sources/{source_id}")
    body = r.json().get("source", {})
    out = {"http_status": r.status_code, **{k: body.get(k) for k in
           ("source_id", "source_filename", "page_start", "pdf_available", "pdf_page",
            "pdf_url", "source_available", "source_format")}}
    record("source_detail", purpose="演示 PDF 第 3 页引用", **out)
    if body.get("pdf_url"):
        f = client.get(body["pdf_url"].split("#")[0])
        out["file_http_status"] = f.status_code
        out["pdf_magic"] = f.content[:5] == b"%PDF-" if f.content else False
        out["pdf_bytes"] = len(f.content)
        record("source_pdf_file", purpose="演示 PDF 第 3 页引用", **out)
    return out


def run(phase: str) -> dict:
    client = httpx.Client(base_url=BASE, timeout=180)
    r = client.post("/auth/login", json={"username": QA_USER, "password": PASSWORD})
    assert r.status_code == 200, "QA login failed"
    courses = client.get("/courses").json().get("courses", [])
    by_code = {c["code"]: c["id"] for c in courses}
    course_id = by_code["DS2026"]
    record("setup", phase=phase, account=QA_USER, password_in_evidence=False,
           courses=[{k: c[k] for k in ("id", "code", "name")} for c in courses],
           ds2026_course_id=course_id,
           config={"prompt_version": VALUES.get("PROMPT_VERSION"),
                   "generation_model": VALUES.get("GENERATION_MODEL"),
                   "top_k": VALUES.get("TOP_K")})
    docs = client.get(f"/courses/{course_id}/documents").json()
    record("ds2026_documents", phase=phase, documents=docs)

    if phase == "before":
        for q in SCOPE_QUESTIONS:
            conv = new_conversation(client, course_id, "scope-refusal")
            out = ask(client, course_id, conv, q, label="scope_question", purpose=q)
            refused(out, q)
        conv = new_conversation(client, course_id, "normal+example follow-up")
        first = ask(client, course_id, conv, BASE_QUESTION,
                    label="normal_course_question", purpose="普通课程问题")
        completed(first, "普通课程问题")
        follow = ask(client, course_id, conv, EXAMPLE_FOLLOWUP,
                     label="example_followup", purpose="v2 举例追问不回归")
        completed(follow, "v2 举例追问")
        expect("辅助理解示例" in (follow["answer"] or ""),
               "v2 举例追问仍生成明确标注的辅助理解示例")
    else:
        conv = new_conversation(client, course_id, "B: scope answered from demo PDF")
        out = ask(client, course_id, conv, SCOPE_AFTER_QUESTION,
                  label="B_scope_question", purpose="加入范围后同题 A/B")
        completed(out, "加入复习范围后的范围问题")
        answer = out["answer"] or ""
        expect(all(k in answer for k in ("冒泡排序", "插入排序", "快速排序", "归并排序")),
               "B 回答列出资料明确的三种必掌握算法并提到归并排序")
        expect("拓展阅读" in answer, "B 回答说明归并排序是拓展阅读")
        expect("归并排序属于本次必考" not in answer and "归并排序是必考" not in answer,
               "B 回答没有把归并排序说成必考")
        demo_sources = [s for s in (out["sources"] or []) if s.get("source_filename") == DEMO_PDF]
        record("demo_pdf_sources", count=len(demo_sources), sources=demo_sources)
        expect(bool(demo_sources), "B 回答引用了演示用复习范围 PDF")
        page3 = [s for s in demo_sources if s.get("page_start") == 3]
        expect(bool(page3), "B 回答引用了演示 PDF 第 3 页")
        if page3:
            detail = source_detail(client, page3[0]["source_id"])
            expect(detail.get("pdf_available") is True and detail.get("pdf_page") == 3,
                   "B 引用的 /sources/{id} 返回 pdf_available=true / pdf_page=3")
            expect(detail.get("file_http_status") == 200 and detail.get("pdf_magic") is True,
                   "B 引用可打开受控同源 PDF 原文")
        conv2 = new_conversation(client, course_id, "B: unsupported question")
        noans = ask(client, course_id, conv2, NO_ANSWER_QUESTION,
                    label="unsupported_question", purpose="无答案类仍拒答")
        refused(noans, "无答案类问题")
        conv3 = new_conversation(client, course_id, "B: normal + v2 example")
        base = ask(client, course_id, conv3, BASE_QUESTION,
                   label="normal_course_question", purpose="普通课程问题无回归")
        completed(base, "普通课程问题")
        follow = ask(client, course_id, conv3, EXAMPLE_FOLLOWUP,
                     label="example_followup", purpose="v2 举例追问无回归")
        completed(follow, "v2 举例追问")
        # The other open course has NO scope document: course isolation must
        # stop common-sense answers there too (GATE3 plan §4.3 acceptance).
        if TEST_COURSE in by_code:
            test_id = by_code[TEST_COURSE]
            isolated = new_conversation(client, test_id, "course isolation")
            iso = ask(client, test_id, isolated, SCOPE_AFTER_QUESTION,
                      label="isolated_course_scope_question", purpose="无范围课程不得靠常识作答")
            refused(iso, "无复习范围的独立课程")
    client.close()
    return {"phase": phase, "records": RECORDS, "assertions": ASSERTIONS,
            "failures": FAILURES, "passed": not FAILURES,
            "steps": len(RECORDS), "assertions_passed": len(ASSERTIONS)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=("before", "after"), required=True)
    phase = ap.parse_args().phase
    result = run(phase)
    out = ROOT / "logs" / f"gate4_{phase}_evidence.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if phase == "after":
        before_path = ROOT / "logs" / "gate4_before_evidence.json"
        merged = {"note": "真实 A/B 对照；无 Hit@5/正确率等评估指标，50 题评估未开始",
                  "prompt_version": "grounded-v3",
                  "before": json.loads(before_path.read_text(encoding="utf-8")) if before_path.exists() else None,
                  "after": result}
        (ROOT / "logs" / "gate4_ab_evidence.json").write_text(
            json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"RESULT phase={phase} passed={result['passed']} "
          f"steps={result['steps']} assertions={result['assertions_passed']} "
          f"failures={len(FAILURES)}")
    if FAILURES:
        print("FAILED: " + " | ".join(FAILURES))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
