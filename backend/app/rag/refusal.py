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

Design (revised after the third review; conservative whitelist):

* **Default is ``completed``.** Converting a turn to a fixed refusal is only
  allowed when *every* sentence is positively recognised as one of: a pure
  structural heading, a neutral framing line, a strict absence claim, or a
  conclusion-free concession. Anything unrecognised — including any novel
  conclusion wording — stays ``substantive``.
* Headings must be an exact structural label from a closed whitelist
  (``共同点``/``复杂度``/``稳定性`` …). Bold lines, list items and Markdown
  headings carrying any other text are substantive, so "### 快速排序比冒泡排序快",
  "### 快速排序需要额外空间" and "### 快速排序通过分治实现排序" are never headings.
* Framing lines must be a material lead-in + an enumerated neutral tail +
  colon. A framing-looking line that carries a statement
  ("根据本次课程资料整理，快速排序的平均时间复杂度为 O(n log n)：") is
  substantive.
* Absence claims are matched by a strict full-clause template: a material
  subject + an absence verb + an object that is *only* the asked target
  (quoted question terms or question-derived tokens) with no trailing
  continuation. "没有给出X同时其平均时间复杂度为 O(n log n)" fails because the
  object contains tokens outside the whitelist.
* Concessions must be pure neutral topic mentions: every clause after the
  material subject is tokenised **entirely** by a closed neutral vocabulary
  (topic nouns, mention verbs, structural particles, and explicitly
  enumerated evaluation-method phrases). Any surviving predicate, quantity,
  comparison or formula token makes the sentence substantive.
* At least one absence clause must target the asked question. The labelled
  auxiliary example allowed by prompt rule 6 always keeps it ``completed``.
"""
from __future__ import annotations

import re

ABSENCE_ONLY_REASON = "absence_claim_without_answer"

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?])|\n+")
_CLAUSE_SPLIT = re.compile(r"[，,；;]")
_CONTRAST_SPLIT = re.compile(r"(?:但是|但|不过|然而|可是|却|而是)")
_CITATION_RE = re.compile(r"\[\d+\]")
_BULLET_RE = re.compile(r"^\s*(?:[-*•·]+|\d+[.、)])\s*")

_MATERIAL = (
    r"(?:本次(?:提供|检索到)?的?|当前|上述|这些|所给|现有|提供的?)?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)"
)
_ABSENCE_VERB = (
    r"(?:并)?(?:"
    r"(?:没有|未|并未|无法|未能|不足以)(?:直接|在[^。！？!?\n]{0,8}中)?"
    r"(?:给出|提供|提到|提及|写明|明确写明|说明|包含|收录|记载|列出|涉及|"
    r"出现|声明|标注|写出|指出|确认|判断|证明|得出|回答)"
    r"|不能(?:直接|据此|依据)?(?:确认|判断|说明|证明|得出|回答)"
    r")"
)
_ABSENCE_VERB_RE = re.compile(_ABSENCE_VERB)

# ---------------------------------------------------------------------------
# Structural headings: closed whitelist of pure labels only.
# ---------------------------------------------------------------------------
_STRUCTURAL_HEADINGS = frozenset({
    "共同点", "复杂度", "时间复杂度", "空间复杂度", "稳定性", "效率", "区别",
    "差异", "对比", "比较", "联系", "区别与联系", "空间复杂度区别",
    "时间复杂度区别", "稳定性区别", "效率区别", "共同点与复杂度",
    "关于复杂度", "关于稳定性", "关于空间复杂度", "关于时间复杂度",
    "关于效率", "总结", "小结", "结论", "概述", "简介", "定义", "原理",
    "步骤", "流程", "说明", "补充说明", "主要内容", "要点",
})
_HEADING_LABEL_RE = re.compile(r"^[\u4e00-\u9fff]{2,10}$")

# ---------------------------------------------------------------------------
# Strict framing lines: material lead-in + enumerated neutral tail + colon.
# ---------------------------------------------------------------------------
_FRAMING_TAIL = (
    r"(?:的)?(?:整理|内容|信息|说明|总结|分析|对比|比较|区别|差异|情况)?"
    r"(?:如下)?"
)
_FRAMING_RE = re.compile(
    r"^(?:根据|依据|结合|基于|按照)?(?:本次|当前)?(?:提供|检索到)?的?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)+(?:中|里)?"
    r"[，,]?\s*" + _FRAMING_TAIL + r"\s*[:：]\s*$"
)
_FRAMING_CLAUSE_RE = re.compile(
    r"^(?:根据|依据|结合|基于|按照)?(?:本次|当前)?(?:提供|检索到)?的?(?:课程)?"
    r"(?:资料|片段|教材|原文|上下文|文档|材料|内容)+(?:中|里)?(?:整理|内容|信息)?$"
)
_SUMMARY_LEAD_RE = re.compile(
    r"^(?:因此|所以|综上(?:所述)?|由此可见|可见|总之|总而言之|据此)[，,]?\s*"
)

# ---------------------------------------------------------------------------
# Closed neutral vocabulary. Every token is a topic noun, a meta/mention verb,
# a particle/connector, or an enumerated neutral evaluation-method phrase.
# No predicate/adjective/quantity/comparison/formula tokens are admitted.
# ---------------------------------------------------------------------------
_METHOD_PLACEHOLDER = "§method§"
_METHOD_PHRASE_RE = re.compile(
    r"(?:可(?:以)?)?(?:采用|通过|使用)"
    r"(?:实际测试|理论估算|实验测试|测试验证|运行算法|监控记录|测试|实验|估算|评估)"
    r"(?:进行)?"
)
_NEUTRAL_WORDS = (
    # material / framing
    "根据本次课程资料整理", "本次检索到的片段", "本次提供的教材片段",
    "本次提供的片段", "提供的教材片段", "提供的片段", "现有片段", "上述片段",
    "这些片段", "本次资料", "本次片段", "课程资料", "教材片段", "资料", "片段",
    "教材", "原文", "上下文", "文档", "材料", "内容", "信息", "根据", "依据",
    "结合", "基于", "按照", "整理", "提供", "检索到", "本次", "当前", "现有",
    "所给", "上述", "这些", "该", "此", "这一", "其",
    # particles / connectors
    "的", "地", "了", "和", "与", "及", "以及", "并", "并且", "且", "同时",
    "另外", "此外", "也", "还", "另", "均", "都", "只", "仅", "仅仅", "只是",
    "主要", "关于", "对于", "对", "在", "于", "中", "里", "上", "下", "内",
    "之间", "方面", "等", "进行", "或", "分别", "各自", "相互", "基本", "对应",
    "具体",
    # mention / definition verbs
    "提到", "提及", "指出", "说明", "介绍", "涉及", "讨论", "描述", "包括",
    "包含", "涵盖", "列举", "列出", "围绕", "覆盖", "聚焦", "集中在", "集中于",
    "集中", "给出", "定义", "举例", "分析", "讲解", "讲了", "指", "即", "总结",
    "对比", "比较",
    # topics
    "时间复杂度", "平均时间复杂度", "最差时间复杂度", "最好时间复杂度",
    "空间复杂度", "复杂度", "空间效率", "时间效率", "效率原因", "缓存使用效率",
    "算法效率评估", "效率评估", "评估方法", "算法效率", "评估", "估算",
    "实际测试", "理论估算", "运行算法", "监控记录", "实验测试", "测试验证",
    "测试实验", "实验", "测试", "算法流程", "算法步骤", "算法", "流程", "步骤",
    "过程", "原理", "思路", "方法", "概念", "含义", "特点", "特性", "性质",
    "分类", "类型", "例子", "示例", "应用", "场景", "背景", "区别", "差异",
    "联系", "关系", "作用", "意义", "基准数优化", "基准数", "优化",
    "递归深度优化", "递归深度", "递归", "深度", "退化情况处理", "退化情况",
    "情况", "处理", "哨兵划分步骤", "哨兵划分流程", "哨兵划分", "划分",
    "单元操作开销", "单元操作", "开销", "运行耗时", "运行时间", "耗时", "时间",
    "空间", "内存空间", "内存", "大小",
    "占用", "峰值", "数值", "数字", "指标", "结果", "数据", "实测",
    "快速排序", "冒泡排序", "归并排序", "选择排序", "插入排序", "堆排序",
    "希尔排序", "计数排序", "基数排序", "桶排序", "二叉树", "二叉搜索树",
    "前序遍历", "中序遍历", "后序遍历", "层序遍历", "深度优先遍历",
    "广度优先遍历", "深度优先搜索", "遍历", "排序", "堆", "堆化", "队列",
    "栈", "数组", "链表", "图", "树", "节点", "元素", "操作",
    # units / alnum target tokens
    "mb", "ms", "毫秒", "毫秒数", "秒数", "秒", "万", "条", _METHOD_PLACEHOLDER,
)
_NEUTRAL_TOKEN_RE = re.compile(
    "|".join(re.escape(t) for t in sorted(set(_NEUTRAL_WORDS), key=len, reverse=True))
)
_TOKEN_PUNCT_RE = re.compile(
    r"[\s，,、；;：:。！？!?（）()“”‘’\"'《》〈〉【】\[\]{}·—\-…/\\|+#*_`~]+"
)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")

_CONTINUATION_RE = re.compile(r"^(?:以及|并且?|且|同时|也|还|另|另外|此外)")
_DEFINITION_LEAD_RE = re.compile(r"^(?:即|指)")
_TOPIC_LEAD_RE = re.compile(r"^(?:关于|对于|对)")
_MATERIAL_SUBJECT_RE = re.compile(r"(?:资料|片段|教材|原文|上下文|文档|材料)")
_MENTION_MARKER_RE = re.compile(
    r"(?:提到|提及|指出|说明|介绍|涉及|讨论|描述|包括|包含|涵盖|列举|列出|"
    r"围绕|覆盖|聚焦|给出|定义|举例|分析|讲解|集中(?:在|于)?)"
)

# Strict absence clause templates.
_STD_ABSENCE_RE = re.compile(
    r"^(?P<pre>.*?)" + _MATERIAL + r"(?:中|里)?\s*(?:也|还|并|且|均|都|仍)?\s*"
    + _ABSENCE_VERB + r"\s*(?P<obj>.*)$"
)
_BARE_ABSENCE_RE = re.compile(
    r"^(?:也|还|另外|同时|均|都)?\s*" + _ABSENCE_VERB + r"\s*(?P<obj>.*)$"
)
_SUMMARY_ABSENCE_RE = re.compile(
    r"^(?:都|均)?(?:不能|无法|不足以)(?:直接|据此|仅依据|仅凭|依据片段)?"
    r"(?:确认|判断|说明|证明|得出|回答)(?:教材|资料|片段|原文)?(?:是否)?"
    r"(?:给出了?|提供了?|包含|有)?(?P<obj>.*)$"
)

_QUOTED_RE = re.compile(r"“([^”]*)”|「([^」]*)」|\"([^\"]*)\"|‘([^’]*)’")


class _QCtx:
    __slots__ = ("grams", "numbers")

    def __init__(self, questions):
        self.grams: set[str] = set()
        self.numbers: set[str] = set()
        for q in questions or ():
            if not q:
                continue
            self.grams |= _bigrams(q)
            self.numbers |= set(_NUMBER_RE.findall(q))


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text or "") if s.strip()]


def _clauses(norm: str) -> list[str]:
    return [c.strip() for c in _CLAUSE_SPLIT.split(norm or "") if c.strip()]


def _normalize(sentence: str) -> str:
    s = _CITATION_RE.sub("", sentence or "")
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = _BULLET_RE.sub("", s)
    s = re.sub(r"[。！？!?]+\s*$", "", s).strip()
    return re.sub(r"\s+", " ", s).strip()


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text or "").lower()
    grams = {t[i:i + 2] for i in range(max(0, len(t) - 1))}
    return {g for g in grams if re.search(r"[\u4e00-\u9fff0-9a-z]", g)}


def _overlap_count(q_grams: set[str], text: str) -> int:
    return len(q_grams & _bigrams(_CITATION_RE.sub("", text or "")))


def _norm_target(text: str) -> str:
    s = _CITATION_RE.sub("", text or "")
    s = re.sub(r"[“”‘’\"「」\s]", "", s)
    return s.lower()


def _neutral_phrase(text: str, q_ctx: _QCtx | None = None,
                    *, allow_numbers: bool = False) -> bool:
    """True only if *every* token of the text is in the closed vocabulary."""
    t = _CITATION_RE.sub("", text or "")
    t = _METHOD_PHRASE_RE.sub(_METHOD_PLACEHOLDER, t).lower()
    t = _TOKEN_PUNCT_RE.sub("", t)
    if not t:
        return False
    pos = 0
    while pos < len(t):
        m = _NEUTRAL_TOKEN_RE.match(t, pos)
        if m:
            pos = m.end()
            continue
        if allow_numbers and q_ctx is not None:
            m = _NUMBER_RE.match(t, pos)
            if m and m.group(0) in q_ctx.numbers:
                pos = m.end()
                continue
        return False
    return True


def _is_framing(norm: str) -> bool:
    return bool(_FRAMING_RE.match(norm))


def _heading_label(raw: str) -> str:
    s = raw.strip()
    s = re.sub(r"^#{1,6}\s*", "", s)
    s = _BULLET_RE.sub("", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = _CITATION_RE.sub("", s)
    return s.strip().strip(":：").strip()


def _is_heading(raw: str, norm: str) -> bool:
    if not raw.strip() or _FRAMING_RE.match(norm):
        return False
    if _ABSENCE_VERB_RE.search(norm):
        return False
    label = _heading_label(raw)
    if label not in _STRUCTURAL_HEADINGS:
        return False
    if not _HEADING_LABEL_RE.match(label):
        return False
    # No other text may share the line.
    return label == _heading_label(raw)


def _has_material(text: str) -> bool:
    return bool(_MATERIAL_SUBJECT_RE.search(text))


def _has_mention_marker(text: str) -> bool:
    return bool(_MENTION_MARKER_RE.search(text))


def _neutral_mention_clause(piece: str) -> bool:
    """A clause made only of closed-vocabulary neutral tokens.

    The vocabulary has no predicate/comparison/quantity/formula tokens, so a
    pure neutral phrase is a topic mention or a label, never a conclusion.
    """
    return _neutral_phrase(piece)


def _neutral_claim_part_ok(part: str) -> bool:
    clauses = [c.strip() for c in _CLAUSE_SPLIT.split(part or "") if c.strip()]
    if not clauses:
        return False
    first = clauses[0]
    if not (_has_material(first) and _has_mention_marker(first)
            and _neutral_phrase(first)):
        return False
    return all(_neutral_phrase(clause) for clause in clauses[1:])


def _object_ok(obj: str, q_ctx: _QCtx) -> bool:
    """The absence object must be nothing but the asked target."""
    obj = (obj or "").strip()
    if not obj:
        return False
    matches = list(_QUOTED_RE.finditer(obj))
    if matches:
        for m in matches:
            quoted = next((g for g in m.groups() if g is not None), "")
            core = _norm_target(quoted)
            grams = _bigrams(core)
            if len(core) < 2 or not grams or not grams <= q_ctx.grams:
                return False
        remainder = _QUOTED_RE.sub(" ", obj)
        if remainder.strip() and not _neutral_phrase(
                remainder, q_ctx, allow_numbers=True):
            return False
    else:
        if not _neutral_phrase(obj, q_ctx, allow_numbers=True):
            return False
    return _overlap_count(q_ctx.grams, _norm_target(obj)) >= 2


def _absence_clause(piece: str, q_ctx: _QCtx, *, allow_bare: bool) -> bool:
    piece = (piece or "").strip()
    if not piece:
        return False
    m = _SUMMARY_ABSENCE_RE.match(piece)
    if m:
        return _object_ok(m.group("obj"), q_ctx)
    m = _STD_ABSENCE_RE.match(piece)
    if m:
        pre = m.group("pre").strip()
        if pre and not _neutral_phrase(pre, q_ctx):
            return False
        return _object_ok(m.group("obj"), q_ctx)
    if allow_bare:
        m = _BARE_ABSENCE_RE.match(piece)
        if m:
            return _object_ok(m.group("obj"), q_ctx)
    return False


def _absence_sentence_ok(norm: str, q_ctx: _QCtx) -> bool:
    norm = _SUMMARY_LEAD_RE.sub("", norm)
    has_overlap = False
    for clause in _clauses(norm):
        pieces = [p.strip() for p in _CONTRAST_SPLIT.split(clause) if p.strip()]
        for idx, piece in enumerate(pieces):
            if _absence_clause(piece, q_ctx, allow_bare=True):
                has_overlap = True
                continue
            if idx > 0:
                # Text after 但/不过/然而/却/而是 must itself be a strict
                # negated absence claim.
                return False
            if _FRAMING_CLAUSE_RE.match(piece):
                continue
            if _neutral_mention_clause(piece):
                continue
            return False
    return has_overlap


def _concession_sentence_ok(norm: str, q_ctx: _QCtx) -> bool:
    parts = _CONTRAST_SPLIT.split(norm)
    if not _neutral_claim_part_ok(parts[0]):
        return False
    for part in parts[1:]:
        if not _absence_clause(part.strip(), q_ctx, allow_bare=True):
            return False
    return True


def _classify(sentence: str, q_ctx: _QCtx) -> str:
    raw = sentence.strip()
    norm = _normalize(raw)
    if not norm:
        return "empty"
    if _is_framing(norm):
        return "framing"
    if _is_heading(raw, norm):
        return "heading"
    if _absence_sentence_ok(norm, q_ctx):
        return "absence"
    if _concession_sentence_ok(norm, q_ctx):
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
    q_ctx = _QCtx(questions)
    if not q_ctx.grams:
        return False

    absence_seen = False
    for sent in sents:
        role = _classify(sent, q_ctx)
        if role == "substantive":
            return False
        if role == "absence":
            absence_seen = True
    return absence_seen
