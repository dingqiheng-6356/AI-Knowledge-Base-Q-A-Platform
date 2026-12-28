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
path (``sources=[]``).

Design (revised after review of ca4ef21): the predicate is *whole-answer*.
Every sentence of the answer must be one of

* a leading framing/heading (no factual claim),
* an absence statement ("本次片段没有给出……") whose object overlaps the
  asked question by at least two bigrams, or
* a concession ("片段仅提到……") pointing at related-but-insufficient material.

At least one absence statement must be present. If *any* sentence carries
substantive content (definition, steps, comparison, conclusion, ...), the
answer stays ``completed`` even when it also admits that some detail is
missing. This is what keeps real answers such as "回答共同点后补充说明复杂度
未直接给出" from being converted into refusals. A positive contrast
("但没有给出…，但给出了算法步骤…") or the labelled auxiliary example allowed
by prompt rule 6 also keeps the answer ``completed``.
"""
from __future__ import annotations

import re

ABSENCE_ONLY_REASON = "absence_claim_without_answer"

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?])|\n+")
_CITATION_RE = re.compile(r"\[\d+\]")
_BULLET_RE = re.compile(r"^\s*(?:[-*•·]+|\d+[.、)])\s*")

_MATERIAL = (
    r"(?:本次(?:提供|检索到)?的?|当前|上述|这些|所给|现有|提供的?)?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)"
)
_ABSENCE_VERB = (
    r"(?:并)?(?:没有|未|并未|无法|未能|不足以)(?:直接|在[^。！？!?\n]{0,8}中)?"
    r"(?:给出|提供|提到|提及|写明|明确写明|说明|包含|收录|记载|列出|涉及|"
    r"出现|声明|标注|写出|指出)"
)
_ABSENCE_RE = re.compile(
    _MATERIAL + r"[^。！？!?\n]{0,24}?" + _ABSENCE_VERB + r"(?P<obj>[^。！？!?\n]{0,80})"
)
# "但/不过/然而/而是/却 + positive verb" means the answer does supply content.
# A negated verb ("但未列出…", "但没有给出…") is NOT a positive contrast.
_POSITIVE_CONTRAST_RE = re.compile(
    r"(?:但|不过|然而|而是|却)(?P<between>[^。！？!?\n]{0,8}?)"
    r"(?:给出|提供|说明|列出|包含|指出|写明|定义|介绍了|讲了|分析了)"
)
_NEGATION_RE = re.compile(r"(?:未|没|无|不|并非|无法)")


def _has_positive_contrast(text: str) -> bool:
    for m in _POSITIVE_CONTRAST_RE.finditer(text or ""):
        if not _NEGATION_RE.search(m.group("between")):
            return True
    return False
# Concession: the sentence is *led* by a material subject + "仅/只/主要 + listing
# verb". Anchoring the marker near the start prevents a substantive sentence
# that merely contains a concessive clause from being classified as concession.
_CONCESSION_RE = re.compile(
    r"^\s*(?:根据本次课程资料整理[，,]?\s*)?"
    r"(?:(?:本次(?:提供|检索到)?的?|当前|上述|这些|所给|现有)?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)(?:中|里)?\s*)?"
    r"(?:仅仅|仅|只是|只|主要)\s*"
    r"(?:提到|提及|说明|介绍|给出|涉及|包含|列出|指出|讲了|描述了|"
    r"定义|举例|讨论|围绕|覆盖|聚焦|分析)"
)
_FRAMING_RE = re.compile(
    r"^(?:根据|结合|基于|按照)?(?:本次|当前)?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)(?:整理|内容|信息)?[，,]?\s*"
    r"[^。！？!?]{0,80}?(?:如下\s*[:：]?|[:：])\s*$"
)
_CLAIM_VERB_RE = re.compile(
    r"(?:是|为|指|即|属于|包括|包含|具有|能够|可以|需要|需|占|达|等于|优于|高于|低于)"
)
_SENT_PUNCT_RE = re.compile(r"[。！？!?；;，,]")
_BOLD_LINE_RE = re.compile(r"^\*\*[^*]{1,24}\*\*\s*[:：]?$")
_NUM_BOLD_LINE_RE = re.compile(r"^\d+[.、)]\s*\*\*[^*]{1,24}\*\*\s*[:：]?$")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text or "") if s.strip()]


def _normalize(sentence: str) -> str:
    s = _CITATION_RE.sub("", sentence or "")
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = _BULLET_RE.sub("", s)
    return re.sub(r"\s+", " ", s).strip()


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text or "").lower()
    grams = {t[i:i + 2] for i in range(max(0, len(t) - 1))}
    return {g for g in grams if re.search(r"[\u4e00-\u9fff0-9a-z]", g)}


def _overlap_count(q_grams: set[str], text: str) -> int:
    return len(q_grams & _bigrams(_CITATION_RE.sub("", text or "")))


def _is_framing(norm: str) -> bool:
    return bool(_FRAMING_RE.match(norm))


def _is_heading(raw: str, norm: str) -> bool:
    s = raw.strip()
    if not s or s.startswith("#"):
        return bool(s)
    if _BOLD_LINE_RE.match(s) or _NUM_BOLD_LINE_RE.match(s):
        return True
    if len(norm) <= 18 and not _SENT_PUNCT_RE.search(norm) and not _CLAIM_VERB_RE.search(norm):
        # Short label line such as "1. 共同点" / "关于复杂度" / "空间复杂度区别".
        return bool(re.match(r"^(?:\d+[.、)]\s*)?[\u4e00-\u9fffA-Za-z0-9/（）()·\-\s]+$", norm))
    return False


def _classify(sentence: str, q_grams: set[str]) -> str:
    raw = sentence.strip()
    norm = _normalize(raw)
    if not norm:
        return "empty"
    if _is_framing(norm):
        return "framing"
    if _is_heading(raw, norm):
        return "heading"
    m = _ABSENCE_RE.search(norm)
    if m and _overlap_count(q_grams, m.group("obj")) >= 2:
        return "absence"
    if _CONCESSION_RE.match(norm):
        return "concession"
    return "substantive"


def is_absence_only_answer(answer: str, questions: tuple[str, ...] | list[str]) -> bool:
    """True only if the WHOLE answer is absence/concession content (see doc)."""
    text = (answer or "").strip()
    if not text or "辅助理解示例" in text:
        return False
    sents = _sentences(text)
    if not sents:
        return False
    q_grams: set[str] = set()
    for q in questions:
        if q:
            q_grams |= _bigrams(q)
    if not q_grams:
        return False

    roles: list[str] = []
    absence_seen = False
    for i, sent in enumerate(sents):
        role = _classify(sent, q_grams)
        if role == "substantive":
            return False
        if role == "absence":
            norm = _normalize(sent)
            m = _ABSENCE_RE.search(norm)
            window = norm[m.start("obj"):] if m else norm
            if _has_positive_contrast(window):
                return False
            if i + 1 < len(sents) and _has_positive_contrast(_normalize(sents[i + 1])):
                return False
            absence_seen = True
        roles.append(role)
    return absence_seen
