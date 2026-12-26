"""PDF/TXT parsing with real 1-based PDF page numbers; TXT pages stay NULL."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


class EmptyTextError(RuntimeError):
    """No text layer: likely a scanned PDF. First version only supports text PDFs/TXT."""


class ParserUnavailable(RuntimeError):
    """PyMuPDF missing or unreadable file; report as blocker, do not fake text."""


@dataclass(frozen=True)
class ParsedBlock:
    page: int | None  # 1-based physical PDF page; None for TXT (never fabricated)
    text: str
    char_start: int
    char_end: int


@dataclass(frozen=True)
class ParsedDocument:
    source_filename: str
    mime_type: str
    blocks: list[ParsedBlock]
    full_text: str


def _blocks_from_pages(pages: list[tuple[int | None, str]], mime_type: str, name: str) -> ParsedDocument:
    blocks: list[ParsedBlock] = []
    parts: list[str] = []
    offset = 0
    for page, text in pages:
        for para in re.split(r"\n\s*\n+", text):
            cleaned = para.strip()
            if not cleaned:
                continue
            if parts:
                offset += 2  # paragraphs joined by "\n\n"
            start = offset
            end = start + len(cleaned)
            blocks.append(ParsedBlock(page=page, text=cleaned, char_start=start, char_end=end))
            parts.append(cleaned)
            offset = end
    full_text = "\n\n".join(parts)
    if not blocks:
        raise EmptyTextError("no extractable text")
    return ParsedDocument(source_filename=name, mime_type=mime_type, blocks=blocks, full_text=full_text)


def parse_pdf(path: Path | str) -> ParsedDocument:
    path = Path(path)
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24.3 canonical module name
    except ImportError:
        try:
            import fitz  # older PyMuPDF releases
        except ImportError as exc:
            raise ParserUnavailable("PyMuPDF is not installed") from exc
    try:
        with fitz.open(str(path)) as doc:
            pages = [(i + 1, page.get_text("text")) for i, page in enumerate(doc)]
    except Exception as exc:
        raise ParserUnavailable(f"PDF parse failed: {type(exc).__name__}") from exc
    return _blocks_from_pages(pages, "application/pdf", path.name)


def parse_txt(path: Path | str) -> ParsedDocument:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ParserUnavailable(f"TXT parse failed: {type(exc).__name__}") from exc
    return _blocks_from_pages([(None, text)], "text/plain", path.name)


def parse_document(path: Path | str) -> ParsedDocument:
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        return parse_pdf(path)
    if suffix == ".txt":
        return parse_txt(path)
    raise ParserUnavailable(f"unsupported file type: {suffix}")
