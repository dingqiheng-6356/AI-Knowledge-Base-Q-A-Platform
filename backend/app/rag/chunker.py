"""Length-bounded, single-overlap chunker over a contiguous normalized source.

Contract (Gate 1 review P0-1):
  * Every chunk is ONE contiguous slice of the normalized source:
        content == source[char_start:char_end]
    so offsets/snippets are genuinely traceable back to the original text.
  * Overlap is applied exactly once per pair of adjacent chunks (the next
    window starts ``overlap`` characters before the previous window ended).
    No carry pieces are inserted, no extra "\\n\\n" is fabricated.
  * len(content) <= chunk_size always (character measure, Python len()).
  * Page ranges are derived from the REAL source character positions via a
    page-interval map; overlap characters keep the page they actually came from.

The normalized source is built from ParsedBlocks joined by "\\n\\n" (identical
to ParsedDocument.full_text). Separator characters are attributed to the
preceding block's page. For TXT all pages are None.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from app.constants import CHUNKER_VERSION
from app.rag.parser import ParsedBlock

JOIN = "\n\n"


@dataclass(frozen=True)
class Chunk:
    chunk_index: int
    content: str
    content_sha256: str
    char_start: int
    char_end: int
    page_start: int | None
    page_end: int | None
    token_count: int
    chunker_version: str
    chunk_size: int
    chunk_overlap: int


# (start, end, page): half-open intervals that partition [0, len(source))
PageIntervals = list[tuple[int, int, int | None]]


def normalized_source(blocks: list[ParsedBlock]) -> tuple[str, PageIntervals]:
    """Rebuild the exact source string and its real per-character page map.

    Rejects offsets that do not match the "\\n\\n" join so a caller can never
    silently claim traceability for a mismatched span.
    """
    parts: list[str] = []
    expected = 0
    for i, block in enumerate(blocks):
        if not block.text:
            raise ValueError("ParsedBlock.text must not be empty")
        if block.char_start != expected or block.char_end - block.char_start != len(block.text):
            raise ValueError("ParsedBlock offsets do not match the normalized source")
        parts.append(block.text)
        expected = block.char_end + (len(JOIN) if i + 1 < len(blocks) else 0)
    source = JOIN.join(parts)
    if expected != len(source):
        raise ValueError("ParsedBlock offsets do not cover the normalized source")

    intervals: PageIntervals = []
    for i, block in enumerate(blocks):
        end = blocks[i + 1].char_start if i + 1 < len(blocks) else len(source)
        if intervals and intervals[-1][2] == block.page:
            intervals[-1] = (intervals[-1][0], end, block.page)
        else:
            intervals.append((block.char_start, end, block.page))
    return source, intervals


def page_range(intervals: PageIntervals, start: int, end: int) -> tuple[int | None, int | None]:
    """Pages actually touched by source[start:end]; None pages are ignored."""
    pages = [page for s, e, page in intervals if s < end and e > start and page is not None]
    return (min(pages), max(pages)) if pages else (None, None)


def _paragraph_cut(block_starts: list[int], start: int, end: int, min_fill: int) -> int:
    """Prefer ending a chunk right before a paragraph starts, if it is well filled."""
    best = end
    for boundary in block_starts:
        if boundary <= start:
            continue
        if boundary > end:
            break
        if boundary - start >= min_fill:
            best = boundary
    return best


def chunk_blocks(blocks: list[ParsedBlock], *, size: int = 800, overlap: int = 120,
                 chunker_version: str = CHUNKER_VERSION) -> list[Chunk]:
    if size <= 0 or overlap < 0 or overlap >= size:
        raise ValueError("require size > overlap >= 0")
    if not blocks:
        return []
    source, intervals = normalized_source(blocks)
    if not source:
        return []

    block_starts = [b.char_start for b in blocks[1:]]
    min_fill = max(1, size // 2)
    chunks: list[Chunk] = []
    start = 0
    while start < len(source):
        limit = min(start + size, len(source))
        end = _paragraph_cut(block_starts, start, limit, min_fill)
        content = source[start:end]
        page_start, page_end = page_range(intervals, start, end)
        chunks.append(Chunk(
            chunk_index=len(chunks),
            content=content,
            content_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            char_start=start,
            char_end=end,
            page_start=page_start,
            page_end=page_end,
            token_count=len(content),
            chunker_version=chunker_version,
            chunk_size=size,
            chunk_overlap=overlap,
        ))
        if end == len(source):
            break
        # One and only one overlap: the next window is shifted back by `overlap`.
        # max(start + 1, ...) guarantees forward progress for extreme configs.
        start = max(start + 1, end - overlap)
    return chunks
