"""Create the Gate 4 TEXT-type 3-page demo PDF (self-authored, honestly labelled).

The file is a project demo artefact, explicitly NOT a real teacher-issued exam
scope. It exists so the course knowledge base has a directly written scope
list on page 3, which grounded-v3 may cite. Generated with PyMuPDF + a local
CJK TTF so every page has a real text layer (parse_pdf must extract Chinese).

The scope list is placed late on page 3 so that the frozen para-char-v1
chunker (800/120) produces a chunk whose real page_start is 3 and which
contains the list; the first two pages only carry the disclaimer/instructions.
Nothing in the backend chunker/retriever is changed for this document.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.rag.chunker import chunk_blocks  # noqa: E402
from app.rag.parser import parse_pdf  # noqa: E402

OUT = ROOT / "data" / "ingest" / "数据结构期末复习范围_演示用.pdf"
FONT = Path("C:/Windows/Fonts/simhei.ttf")

DISCLAIMER = "本文档是课程知识库问答平台的项目演示资料，不是任课教师发布的真实考试范围。"
KEY_SENTENCE = "本次需掌握的排序算法：冒泡排序、插入排序、快速排序。"

PAGE1 = "\n".join([
    "数据结构期末复习范围_演示用",
    DISCLAIMER,
    "一、文档用途",
    "本资料由项目方自行编写，用于演示课程知识库问答平台的能力：只有当课程资料中直接写明复习或考试范围时，系统才按该范围作答；没有这类资料时，系统必须明确拒答，而不是依据教材章节或通用常识推断一份复习重点。",
    "二、范围发布说明",
    "以下范围由本课程知识库平台以演示资料形式列出，作为本课程的一份课程资料供问答系统按资料作答。它是演示用的范围清单，不是任课教师发布的真实考试范围，不得据此推断真实考试安排。",
    "三、文档结构",
    "第 1 页：文档用途与免责说明。第 2 页：范围说明与作答口径。第 3 页：资料使用说明与本次需掌握、不列入范围的具体清单。",
    "第 1 页 / 共 3 页",
])

PAGE2 = "\n".join([
    "一、范围说明与作答口径",
    "1. 本演示范围只覆盖第 3 页明确列出的内容，不代表任课教师的真实考试安排，也不代表教材的完整章节目录。",
    "2. 考查侧重：概念理解、手工执行过程、时间与空间复杂度分析。",
    "3. 不在清单中的内容，不因教材中出现过、篇幅较长或属于常见考法，就自动进入本次必考范围。",
    "4. 本资料是课程知识库中的一份课程资料，问答系统只按本资料明确写出的清单作答，不得补充常识性的考试重点。",
    "二、与教材的关系",
    "课程使用的教材是《Hello 算法》数据结构部分，教材中的章节标题、重点回顾与学习建议用于知识学习，不构成考试或复习范围的发布说明。",
    DISCLAIMER,
    "第 2 页 / 共 3 页",
])

# Long, keyword-poor preamble so the chunk that actually starts on page 3
# (overlap of 120 chars pulls the previous chunk into page 2) contains the list.
PAGE3_PREAMBLE = "\n".join([
    "三、资料使用与核对说明",
    "本页是本课程演示复习范围的发布页。为便于核对，先说明资料的使用方式和问答系统的作答口径，具体清单见本页第四部分。",
    "1. 资料身份：本文件由项目方自行编写，随课程资料一起导入课程知识库，属于课程资料的一份，但不是任课教师发布的真实考试安排，也不替代任何正式教学通知。学生若需要了解真实考试安排，应以任课教师或教务渠道发布的信息为准。",
    "2. 检索与引用：问答系统按课程范围检索本资料，回答中的每个说法都要标注对应的引用编号，引用可以打开本文件对应的物理页码并核对原文片段。页码按本文件的实际页数计算，第一页、第二页、第三页分别对应封面说明、范围发布说明与范围清单。",
    "3. 作答口径：当课程资料中没有直接写明范围时，问答系统必须明确说明课程资料不足以回答，不得依据教材章节顺序、篇幅长短、出现频次、章节标题中的回顾或建议字样，也不得依据常见考法或通用课程常识整理出一份看似权威的复习重点。当课程资料中直接写明范围清单时，问答系统只按清单作答，并注明这是根据本次课程资料整理，不追加清单以外的内容。",
    "4. 演示边界：本资料只用于验证有权威课程资料才回答、没有就拒答的差异，不用于评估真实教学质量，也不代表课程组意见。维护者可以自行替换或下线本资料；替换后，问答系统应当只依据当时处于当前有效状态的课程资料作答。",
    "5. 版本与范围：本资料为三页文字型文件，采用可直接提取文字的排版，不使用扫描图片，以便解析、切分、向量化与引用回溯按同一套流程完成。范围清单集中放在本页末尾，便于学生打开第三页后集中核对，也便于问答系统只引用这一页的原文片段。",
])

PAGE3_LIST = "\n".join([
    "四、本次复习范围清单（演示用）",
    KEY_SENTENCE,
    "归并排序属于拓展阅读，不列入本次必考范围。",
    "上述三种需要掌握的算法，要求理解算法思想、能够写出手工执行过程，并能分析时间与空间复杂度。",
    "本清单即为本课程演示复习范围的全部内容；未列出的内容不属于本次必考范围，回答时不得追加清单以外的算法，也不得把归并排序说成必考。",
    DISCLAIMER,
    "第 3 页 / 共 3 页",
])

PAGES = [PAGE1, PAGE2, "\n".join([PAGE3_PREAMBLE, PAGE3_LIST])]


def main() -> None:
    if not FONT.is_file():
        raise SystemExit(f"Chinese TTF not found: {FONT}")
    doc = fitz.open()
    for text in PAGES:
        page = doc.new_page(width=595, height=842)  # A4
        page.insert_font(fontname="cjk", fontfile=str(FONT))
        rect = fitz.Rect(56, 58, 539, 800)
        spare = page.insert_textbox(rect, text, fontname="cjk", fontsize=11.5,
                                    lineheight=1.45, align=fitz.TEXT_ALIGN_LEFT)
        if spare < 0:
            raise SystemExit("text did not fit on the page; reduce font size")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.subset_fonts()  # keep only the CJK glyphs actually used
    doc.save(str(OUT), garbage=4, deflate=True)
    doc.close()

    with fitz.open(str(OUT)) as check:
        pages = [p.get_text("text") for p in check]
    assert len(pages) == 3, f"expected 3 pages, got {len(pages)}"
    assert "项目演示资料" in pages[0] and "不是任课教师发布的真实考试范围" in pages[0]
    assert KEY_SENTENCE in pages[2] and "归并排序属于拓展阅读，不列入本次必考范围" in pages[2]

    parsed = parse_pdf(OUT)
    chunks = chunk_blocks(parsed.blocks, size=800, overlap=120)
    print(f"OK pages={len(pages)} size={OUT.stat().st_size} path={OUT}")
    for i, text in enumerate(pages, 1):
        print(f"page {i}: {len(text.strip())} chars, first line={text.strip().splitlines()[0]}")
    page3_hits = []
    for c in chunks:
        has_list = KEY_SENTENCE in c.content
        print(f"chunk {c.chunk_index}: {c.char_start}-{c.char_end} "
              f"pages={c.page_start}-{c.page_end} has_scope_list={has_list}")
        if c.page_start == 3 and c.page_end == 3 and has_list:
            page3_hits.append(c)
    assert page3_hits, ("no real page-3 chunk contains the scope list; "
                        "adjust the page-3 preamble length")
    print(f"page3_scope_chunks={[c.chunk_index for c in page3_hits]}")


if __name__ == "__main__":
    sys.exit(main())
