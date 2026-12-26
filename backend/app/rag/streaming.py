"""Gate 6 A2: incremental safety filter for streamed answer deltas.

The server knows the allowed citation numbers right after retrieval, so it can
sanitize deltas BEFORE they reach the browser:
  * buffer an incomplete ``[`` fragment across deltas;
  * forward ``[n]`` only when n is in this turn's real candidate set;
  * never flash the internal INSUFFICIENT_EVIDENCE marker to a student;
  * never fabricate or remove real chunk content (final text is still produced
    by resolve_citations + the normal DB write path).

Pure logic, no DB/provider/HTTP dependency, so it is unit-testable.
"""

from __future__ import annotations

import re

from app.rag.prompt import INSUFFICIENT_MARKER

CITATION_RE = re.compile(r"\[(\d{1,3})\]")
PARTIAL_RE = re.compile(r"\[\d{0,3}\Z")


class DeltaSanitizer:
    def __init__(self, allowed_indices):
        self.allowed = set(allowed_indices)
        self.pending = ""          # incomplete "[", "[9" style fragment
        self.head = ""             # undecided opening text (marker detection)
        self.marker_decided = False
        self.is_marker = False
        self.invalid_indices: list[int] = []
        self.emitted_chars = 0

    def _filter(self, text: str) -> str:
        s = self.pending + text
        self.pending = ""
        out: list[str] = []
        i = 0
        while i < len(s):
            if s[i] == "[":
                match = CITATION_RE.match(s, i)
                if match:
                    n = int(match.group(1))
                    if n in self.allowed:
                        out.append(match.group(0))
                    else:
                        self.invalid_indices.append(n)
                    i = match.end()
                    continue
                if PARTIAL_RE.fullmatch(s[i:]):
                    self.pending = s[i:]   # wait for the next delta
                    break
                out.append("[")            # literal bracket (e.g. "[5, 3, 4]")
                i += 1
                continue
            out.append(s[i])
            i += 1
        text_out = "".join(out)
        self.emitted_chars += len(text_out)
        return text_out

    def feed(self, text: str) -> str:
        if not text:
            return ""
        if not self.marker_decided:
            self.head += text
            # Still a prefix of the internal marker: keep buffering.
            if INSUFFICIENT_MARKER.startswith(self.head):
                return ""
            if self.head.startswith(INSUFFICIENT_MARKER):
                self.marker_decided = True
                self.is_marker = True
                return ""          # never flash internal thinking/marker
            self.marker_decided = True
            out = self._filter(self.head)
            self.head = ""
            return out
        return self._filter(text)

    def flush(self) -> str:
        """End-of-stream: release a literal pending bracket, never a marker."""
        if not self.marker_decided and self.head:
            if INSUFFICIENT_MARKER.startswith(self.head):
                # A complete (or partial) marker at EOF was fully suppressed.
                self.marker_decided = True
                self.is_marker = True
                self.head = ""      # half a marker is not student-facing text
            else:
                return self.feed("")
        if self.pending:
            tail = self.pending
            self.pending = ""
            # A pending fragment cannot be a valid [n]; keep it as literal text.
            self.emitted_chars += len(tail)
            return tail
        return ""
