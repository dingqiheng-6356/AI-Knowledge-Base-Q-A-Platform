"""Gate 6 batch A: evidence anchors for a single citation [n].

A message_sources row points at a whole chunk (up to 800 chars, possibly
spanning two PDF pages and two sections). That is a real citation, but opening
it at ``page_start`` can show the *wrong* section first. An anchor locates the
smallest original-text span inside that chunk which actually supports the
sentence carrying ``[n]`` in the answer.

Design (no retrieval / chunker / prompt changes):
  * deterministic text matching only (difflib on normalized text), no LLM;
  * returned offsets are LOCAL to the chunk content (== message_sources.snippet),
    so the UI can highlight and scroll inside the snippet it already renders;
  * the PDF page is derived from the REAL per-character page map rebuilt from
    the very same PDF file and parser used at import time. chunk.content is a
    contiguous slice of that source, so ``chunk.char_start + anchor_start``
    maps to exactly one physical page;
  * a failed match is an explicit ``fallback``: never fabricate a highlight or
    a page. Callers then show the whole snippet plus the page-range hint.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sqlalchemy import text

from app.rag.chunker import PageIntervals, normalized_source
from app.rag.parser import parse_pdf

CITATION_RE = re.compile(r"\[(\d+)\]")
SPLIT_RE = re.compile(r"(?<=[。！？；!?;])|\n+")
KEEP_RE = re.compile(r"[^\w]", re.UNICODE)  # \w keeps CJK, letters, digits
BOUNDARY = "\n。！？；!?;"

MIN_BLOCK = 6          # normalized chars in one matching block
MIN_TOTAL = 12         # normalized chars across the chosen sentence
MAX_BACK = 100         # expand backwards at most this far to a natural boundary
MAX_FORWARD = 180
MAX_ANCHOR = 320


@dataclass(frozen=True)
class AnchorResult:
    status: str                     # "matched" | "fallback"
    anchor_text: str | None
    anchor_char_start: int | None
    anchor_char_end: int | None
    anchor_page: int | None
    score: int = 0
    reason: str = ""

    def as_columns(self) -> dict:
        return {
            "anchor_text": self.anchor_text,
            "anchor_page": self.anchor_page,
            "anchor_char_start": self.anchor_char_start,
            "anchor_char_end": self.anchor_char_end,
            "anchor_status": self.status,
        }


def _normalize(text: str) -> tuple[str, list[int]]:
    """Lowercase, drop punctuation/space; keep a map back to original offsets."""
    chars: list[str] = []
    positions: list[int] = []
    for i, ch in enumerate(text):
        if KEEP_RE.match(ch):
            continue
        chars.append(ch.lower())
        positions.append(i)
    return "".join(chars), positions


def _claim_sentences(answer: str, citation_index: int) -> list[str]:
    wanted = f"[{citation_index}]"
    return [seg.strip() for seg in SPLIT_RE.split(answer or "")
            if seg and wanted in seg]


def _expand(text: str, a: int, b: int) -> tuple[int, int]:
    lo = a
    while lo > 0 and a - lo < MAX_BACK and text[lo - 1] not in BOUNDARY:
        lo -= 1
    hi = b
    while hi < len(text) and hi - b < MAX_FORWARD:
        hi += 1
        if text[hi - 1] in BOUNDARY:
            break
    if hi - lo > MAX_ANCHOR:
        hi = lo + MAX_ANCHOR
    return lo, hi


def find_anchor(answer: str, chunk_content: str, citation_index: int) -> AnchorResult:
    """Best real span in chunk_content supporting the sentence(s) with [n].

    Returns local [start, end) offsets; anchor_page is filled by the caller
    with ``page_for_local_offset`` (this function stays free of DB/PDF access).
    """
    if not chunk_content:
        return AnchorResult("fallback", None, None, None, None, reason="empty_chunk")
    claims = _claim_sentences(answer, citation_index)
    if not claims:
        return AnchorResult("fallback", None, None, None, None, reason="no_claim_sentence")
    norm_chunk, chunk_pos = _normalize(chunk_content)
    if len(norm_chunk) < MIN_TOTAL:
        return AnchorResult("fallback", None, None, None, None, reason="chunk_too_short")

    best: tuple[int, str, int, int] | None = None  # (score, reason, a, b) in ORIGINAL offsets
    for claim in claims:
        cleaned = CITATION_RE.sub("", claim)
        cleaned = cleaned.replace("`", "").replace("*", "").replace("#", "")
        norm_claim, _ = _normalize(cleaned)
        if len(norm_claim) < MIN_BLOCK:
            continue
        matcher = difflib.SequenceMatcher(None, norm_claim, norm_chunk, autojunk=False)
        blocks = [blk for blk in matcher.get_matching_blocks() if blk.size >= MIN_BLOCK]
        score = sum(blk.size for blk in blocks)
        if score < MIN_TOTAL:
            continue
        # SequenceMatcher(a=norm_claim, b=norm_chunk): Match.b indexes the CHUNK.
        a = min(chunk_pos[blk.b] for blk in blocks)
        b = max(chunk_pos[blk.b + blk.size - 1] + 1 for blk in blocks)
        if best is None or score > best[0]:
            best = (score, "claim_matched", a, b)
    if best is None:
        return AnchorResult("fallback", None, None, None, None, reason="no_reliable_match")
    a, b = _expand(chunk_content, best[2], best[3])
    return AnchorResult(
        "matched", chunk_content[a:b], a, b, None, score=best[0], reason=best[1],
    )


@lru_cache(maxsize=8)
def page_intervals(pdf_path: str) -> PageIntervals:
    """Rebuild the exact per-character page map of the imported PDF (cached)."""
    path = Path(pdf_path)
    if not path.is_file():
        return []
    return normalized_source(parse_pdf(path).blocks)[1]


def page_for_local_offset(intervals: PageIntervals, char_start: int | None,
                          local_offset: int | None) -> int | None:
    """Physical PDF page of ``source[char_start + local_offset]`` (1-based)."""
    if char_start is None or local_offset is None or not intervals:
        return None
    offset = char_start + local_offset
    for start, end, page in intervals:
        if start <= offset < end:
            return page
    return None


def anchor_for_chunk(conn, answer: str, chunk) -> dict:
    """Compute and return the DB columns for one citation being finalized.

    ``chunk`` is a RetrievedChunk (needs .content, .chunk_id, .citation_index).
    Reuses the same connection/transaction as the message_sources INSERT, so
    the anchor and its citation are written atomically.
    """
    result = find_anchor(answer, chunk.content, chunk.citation_index)
    if result.status == "matched" and result.anchor_char_start is not None:
        row = conn.execute(text("""
            SELECT c.char_start, dv.storage_path
              FROM chunks c JOIN document_versions dv ON dv.id=c.document_version_id
             WHERE c.id=:i
        """), {"i": chunk.chunk_id}).mappings().first()
        if row is not None and row["storage_path"]:
            intervals = page_intervals(str(row["storage_path"]))
            page = page_for_local_offset(intervals, row["char_start"],
                                         result.anchor_char_start)
            if page is not None:
                return AnchorResult(result.status, result.anchor_text,
                                    result.anchor_char_start, result.anchor_char_end,
                                    page, result.score, result.reason).as_columns()
            result = AnchorResult("fallback", None, None, None, None,
                                  result.score, "page_map_unavailable")
    return AnchorResult("fallback", None, None, None, None,
                        result.score, result.reason or "anchor_unavailable").as_columns()


def page_hint(page_start: int | None, page_end: int | None) -> str:
    """Honest fallback text shown when no anchor could be located."""
    if page_start is None:
        return "本引用对应片段无物理页码（TXT），请直接核对完整片段。"
    if page_end is None or page_end == page_start:
        return f"本引用对应片段覆盖第 {page_start} 页，请核对完整片段。"
    return f"本引用对应片段覆盖第 {page_start}–{page_end} 页，请核对完整片段或跳转对应页。"
