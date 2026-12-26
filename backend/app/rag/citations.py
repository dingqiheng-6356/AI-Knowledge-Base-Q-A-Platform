"""Backend citation validation (ARCHITECTURE.md §5.3).

Only indices present in the current retrieval candidate set survive; invalid /
out-of-range / dangling numbers are removed from the answer text as well, so
the UI can never show a clickable citation without a real chunk behind it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

CITATION_RE = re.compile(r"\[(\d+)\]")


@dataclass(frozen=True)
class CitationResolution:
    clean_text: str
    valid_indices: tuple[int, ...]
    invalid_indices: tuple[int, ...]


def resolve_citations(text: str, allowed_indices: set[int]) -> CitationResolution:
    valid: list[int] = []
    invalid: list[int] = []

    def replace(match: re.Match) -> str:
        n = int(match.group(1))
        if n in allowed_indices:
            if n not in valid:
                valid.append(n)
            return match.group(0)
        if n not in invalid:
            invalid.append(n)
        return ""  # strip dangling citation text from the answer

    clean = CITATION_RE.sub(replace, text)
    clean = re.sub(r"[ \t]{2,}", " ", clean)
    clean = re.sub(r"\s+([，。；、！？])", r"\1", clean).strip()
    return CitationResolution(clean, tuple(valid), tuple(invalid))
