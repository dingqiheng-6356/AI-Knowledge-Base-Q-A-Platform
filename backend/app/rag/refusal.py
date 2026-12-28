"""Deterministic no-answer contract guard (defect item: held-out H07).

Contract: a no-answer turn MUST end as ``status='insufficient_evidence'`` with
the fixed refusal text and ``sources=[]``.

grounded-v3 tells the model to emit ``INSUFFICIENT_EVIDENCE`` when the chunks
cannot answer, but for "related concept exists, requested detail missing"
questions (H07: textbook gives quick-sort complexity but no measured memory
peak for 1M items) the model may instead emit a *cited absence statement*:

    "根据本次课程资料整理，本次提供的片段没有给出快速排序在 100 万条数据上的
     实测内存峰值（MB）。片段仅提到空间效率指算法占用内存空间的大小…… [4]"

That is not an answer, yet it carries a valid ``[4]`` so the old flow marked
the turn ``completed`` and persisted one message_source. This pure function
detects that pattern so ``chat.py`` can route it through the fixed refusal
path (``sources=[]``). It is deliberately narrow: an explicit "materials do
not give X" claim whose object overlaps the asked question, with no positive
contrast ("但给出了…") and no substantive non-concession content. Answers that
give a definition/example/steps — including the labelled auxiliary example
allowed by prompt rule 6 — are never converted.
"""
from __future__ import annotations

import re

ABSENCE_ONLY_REASON = "absence_claim_without_answer"

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?])|\n+")
_SENTENCE_RE = re.compile(r"[^。！？!?\n]+[。！？!?]?")
_MATERIAL = (
    r"(?:本次(?:提供|检索到)?的?|当前|上述|这些|所给|现有)?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)"
)
_ABSENCE_VERB = (
    r"(?:并)?(?:没有|未|并未|无法)(?:直接)?"
    r"(?:给出|提供|提到|提及|写明|明确写明|说明|包含|收录|记载|列出|涉及|出现)"
)
_ABSENCE_RE = re.compile(
    _MATERIAL + r"[^。！？!?\n]{0,12}?" + _ABSENCE_VERB + r"(?P<obj>[^。！？!?\n]{0,80})"
)
# "但/不过/然而/而是/却 + positive verb" means the answer does supply content.
_POSITIVE_CONTRAST_RE = re.compile(
    r"(?:但|不过|然而|而是|却)[^。！？!?\n]{0,8}"
    r"(?:给出|提供|说明|列出|包含|指出|写明|定义|介绍了|讲了)"
)
# What may remain after the absence claim: a bare concession pointing at
# related-but-insufficient material ("片段仅提到…", "只说明了…").
_CONCESSION_RE = re.compile(
    r"^\s*(?:根据本次课程资料整理[，,]?\s*)?"
    r"(?:[^。！？!?\n]{0,24}?)?"
    r"(?:仅仅|仅|只是|只)"
    r"(?:提到|提及|说明|介绍|给出|涉及|包含|列出|指出|讲了|描述了|定义)"
)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text or "") if s.strip()]


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text or "").lower()
    grams = {t[i:i + 2] for i in range(max(0, len(t) - 1))}
    return {g for g in grams if re.search(r"[\u4e00-\u9fff0-9a-z]", g)}


def is_absence_only_answer(answer: str, questions: tuple[str, ...] | list[str]) -> bool:
    """True only for a cited "materials do not give X" non-answer (see module doc)."""
    text = (answer or "").strip()
    if not text or "辅助理解示例" in text:
        return False
    sents = _sentences(text)
    matched_idx: int | None = None
    obj = ""
    for i, sent in enumerate(sents):
        m = _ABSENCE_RE.search(sent)
        if not m:
            continue
        window = sent[m.start("obj"):]
        if i + 1 < len(sents):
            window += " " + sents[i + 1]
        if _POSITIVE_CONTRAST_RE.search(window):
            continue
        matched_idx, obj = i, m.group("obj")
        break
    if matched_idx is None:
        return False
    q_grams: set[str] = set()
    for q in questions:
        if q:
            q_grams |= _bigrams(q)
    obj = re.sub(r"\[\d+\]", "", obj)
    overlap = q_grams & _bigrams(obj)
    if not overlap:
        return False
    # Strong overlap (>=2 question bigrams in the "materials lack X" object)
    # is an absence answer on its own, even if the model pads it with a list
    # of related chunks. A single generic overlap ("代码") is not enough: the
    # answer must then be purely a concession ("仅提到…").
    if len(overlap) >= 2:
        return True
    rest = [s for j, s in enumerate(sents) if j != matched_idx]
    return all(_CONCESSION_RE.match(s) for s in rest)
