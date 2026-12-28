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

Design (revised after the second review): the predicate is *whole-answer and
clause-level*.

* Every sentence must be a framing/heading, an absence sentence, or a
  concession sentence. Headings are structural labels only: bold/short lines
  carrying a conclusion ("**快速排序不稳定**", "- 快速排序不稳定") are
  substantive and never whitelisted.
* An absence sentence is accepted only if **every comma/semicolon clause**
  other than the absence clause itself is a framing fragment, another negated
  absence clause, a concession listing, or a neutral continuation without a
  conclusion. "没有给出X，但快速排序的平均复杂度为 O(n log n)" is therefore
  substantive (the clause after 但 states a conclusion).
* A concession sentence must be *led* by material + 仅/只/主要 + listing verb,
  must not contain conclusion markers ("是/为/不同/不稳定/更快/…"), and any
  clause after a contrast conjunction ("但/不过/然而/却") must be a negated
  absence clause ("但没有出现…", "但未列出…").
* At least one absence clause must target the asked question (bigram overlap
  >= 2). Any substantive sentence/clause keeps the answer ``completed``.
  The labelled auxiliary example allowed by prompt rule 6 always keeps it
  ``completed``.
"""
from __future__ import annotations

import re

ABSENCE_ONLY_REASON = "absence_claim_without_answer"

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?])|\n+")
_CLAUSE_SPLIT = re.compile(r"[，,；;]")
_CONTRAST_SPLIT = re.compile(r"(?:但|不过|然而|而是|却)")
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
_ABSENCE_VERB_RE = re.compile(_ABSENCE_VERB)
_ABSENCE_RE = re.compile(
    _MATERIAL + r"[^。！？!?\n]{0,24}?" + _ABSENCE_VERB + r"(?P<obj>[^。！？!?\n]{0,80})"
)
_NEGATION_RE = re.compile(r"(?:未|没|无|不|并非|无法)")

# Concession: the sentence is *led* by a material subject + "仅/只/主要 + listing
# verb". Anchoring the marker near the start prevents a substantive sentence
# that merely contains a concessive clause from being classified as concession.
_CONCESSION_RE = re.compile(
    r"^\s*(?:根据本次课程资料整理[，,]?\s*)?"
    r"(?:(?:本次(?:提供|检索到)?的?|当前|上述|这些|所给|现有|提供的?)?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)(?:中|里)?\s*)?"
    r"(?:仅仅|仅|只是|只|主要)\s*"
    r"(?:提到|提及|说明|介绍|给出|涉及|包含|列出|指出|讲了|描述了|"
    r"定义|举例|讨论|围绕|覆盖|聚焦|分析)"
)
_CONCESSION_CLAUSE_RE = re.compile(
    r"(?:仅仅|仅|只是|只|主要)\s*"
    r"(?:提到|提及|说明|介绍|给出|涉及|包含|列出|指出|讲了|描述了|"
    r"定义|举例|讨论|围绕|覆盖|聚焦|分析)"
)
_LISTING_CLAUSE_RE = re.compile(
    r"^(?:并|且|也|还|以及|同时|其中)?\s*"
    r"(?:涉及|提到|提及|说明|包括|包含|涵盖|围绕|讨论|介绍|列出|描述|分析了?|给出了?)"
)
# A neutral "the chunks mention/define related topics" sentence is allowed as a
# concession only when it carries no conclusion marker anywhere (checked by
# caller). This catches numbered/topical restatements such as
# "片段提到算法效率包括“空间效率”，即算法占用内存空间的大小".
_NEUTRAL_LISTING_RE = re.compile(
    r"^(?:(?:本次(?:提供|检索到)?的?|当前|上述|这些|所给|现有|提供的?)?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)(?:中|里)?\s*"
    r"(?:也|还|另|主要|同时|均|都)?\s*"
    r"[^。！？!?，,；;]{0,20}?)"
    r"(?:提到|提及|指出|说明|介绍|涉及|讨论|描述|包括|包含|列举|列出|"
    r"围绕|覆盖|聚焦|(?:主要)?集中(?:在|于)?)"
)
_CONTINUATION_RE = re.compile(r"^(?:以及|并且?|且|同时|还|也|另|此外)")
_FRAMING_CLAUSE_RE = re.compile(
    r"^(?:根据|结合|基于|按照)?(?:本次|当前)?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)(?:整理|内容|信息)?$"
)
_FRAMING_RE = re.compile(
    r"^(?:根据|结合|基于|按照)?(?:本次|当前)?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)(?:整理|内容|信息)?[，,]?\s*"
    r"[^。！？!?]{0,80}?(?:如下\s*[:：]?|[:：])\s*$"
)
# A heading/framing line must not assert anything. Any negation or claim verb
# turns a short/bold line into substantive content.
_HEADING_CONCLUSION_RE = re.compile(
    r"(?:未|没|无|非|不|是|为|指|即|属于|包括|包含|具有|采用|使用|基于|依赖|"
    r"等于|稳定|相同|不同|一致|无关|相关|优于|高于|低于|大于|小于|"
    r"(?:最|更)(?:快|慢|好|差|优|大|小))"
)
# Conclusions inside an absence/concession sentence. "稳定(?!性)" keeps noun
# labels such as "稳定性" usable while rejecting "不稳定"/"稳定的".
_CONCLUSION_RE = re.compile(
    r"(?:是|为|等于|属于|不稳定|稳定(?!性)|相同|不同|一致|无关|相关|"
    r"优于|高于|低于|大于|小于|(?:最|更)(?:快|慢|好|差|优|大|小)|"
    r"O\s*\\?\()"
)
_SENT_PUNCT_RE = re.compile(r"[。！？!?；;，,]")
_BOLD_LINE_RE = re.compile(r"^\*\*[^*]{1,24}\*\*\s*[:：]?$")
_NUM_BOLD_LINE_RE = re.compile(r"^\d+[.、)]\s*\*\*[^*]{1,24}\*\*\s*[:：]?$")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text or "") if s.strip()]


def _clauses(norm: str) -> list[str]:
    return [c.strip() for c in _CLAUSE_SPLIT.split(norm or "") if c.strip()]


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
    if not s or _FRAMING_RE.match(norm):
        return False
    if _ABSENCE_VERB_RE.search(norm):
        return False
    if _HEADING_CONCLUSION_RE.search(norm):
        return False
    if s.startswith("#"):
        return True
    if _BOLD_LINE_RE.match(s) or _NUM_BOLD_LINE_RE.match(s):
        return True
    if len(norm) <= 18 and not _SENT_PUNCT_RE.search(norm):
        # Short label such as "1. 共同点" / "关于复杂度" / "空间复杂度区别" —
        # already proven to carry no negation or claim verb above.
        return bool(re.match(r"^(?:\d+[.、)]\s*)?[\u4e00-\u9fffA-Za-z0-9/（）()·\-\s]+$", norm))
    return False


def _absence_sentence_ok(norm: str, q_grams: set[str]) -> bool:
    """Every clause must be an absence claim, neutral lead-in, or concession."""
    has_overlap = False
    for c in _clauses(norm):
        if _ABSENCE_VERB_RE.search(c):
            m = _ABSENCE_RE.search(c)
            if m and _overlap_count(q_grams, m.group("obj")) >= 2:
                has_overlap = True
            continue
        if _FRAMING_CLAUSE_RE.match(c):
            continue
        if _CONCESSION_CLAUSE_RE.search(c) and not _CONCLUSION_RE.search(c):
            continue
        if _LISTING_CLAUSE_RE.match(c) and not _CONCLUSION_RE.search(c):
            continue
        if _CONTINUATION_RE.match(c) and not _CONCLUSION_RE.search(c):
            continue
        return False
    return has_overlap


def _concession_sentence_ok(norm: str) -> bool:
    if not (_CONCESSION_RE.match(norm) or _NEUTRAL_LISTING_RE.match(norm)):
        return False
    if _CONCLUSION_RE.search(norm):
        return False
    # Any clause after a contrast conjunction must itself be a negated absence
    # claim ("但没有出现…", "但未列出…"), never a positive conclusion.
    parts = _CONTRAST_SPLIT.split(norm)
    for part in parts[1:]:
        if not _ABSENCE_VERB_RE.search(part):
            return False
        if _CONCLUSION_RE.search(part):
            return False
    return True


def _classify(sentence: str, q_grams: set[str]) -> str:
    raw = sentence.strip()
    norm = _normalize(raw)
    if not norm:
        return "empty"
    if _is_framing(norm):
        return "framing"
    if _is_heading(raw, norm):
        return "heading"
    if _absence_sentence_ok(norm, q_grams):
        return "absence"
    if _concession_sentence_ok(norm):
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

    absence_seen = False
    for sent in sents:
        role = _classify(sent, q_grams)
        if role == "substantive":
            return False
        if role == "absence":
            absence_seen = True
    return absence_seen
