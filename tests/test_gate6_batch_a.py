"""Gate 6 batch A: tests that FAIL if anchors / streaming / topics regress.

Covers:
  A1  anchor = real span inside the chunk, explicit fallback, real page map;
  A2  delta sanitizer (allowed [n], marker suppression, incomplete bracket),
      + ask_stream event sequence, final-only DB completion, retryable failure;
  A3  topic grouping is checked in the real browser (web/tests/*gate6*.mjs),
      because the implementation is TypeScript consumed by Vite.

No fake embedding vectors, no canned model answers as RAG evidence: the event
tests reuse the Gate 2 SQL recorder and a stub provider so control flow (not
model quality) is what is asserted.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app.rag import chat  # noqa: E402
from app.rag.anchor import (AnchorResult, find_anchor, page_for_local_offset,
                            page_hint)
from app.rag.streaming import DeltaSanitizer
from test_gate2_review_fixes import (FakeConn, FakeEngine, OkGuard, StubGenerationProvider,
                                     chunk, default_handler, embedding_result,
                                     generation_result, settings)
from app.providers.generation import GenerationResult  # noqa: E402
from app.providers.base import ProviderError  # noqa: E402

# Real excerpt from chunk 256 (message 572, [4]): a cross-page/cross-section
# chunk whose first half is bubble-sort code and second half is insertion sort.
CHUNK_256_HEAD = ': list[int]):\n""" 冒泡排序（标志优化）"""\nn = len(nums)\n'
CHUNK_256_TAIL = ('11.4 插入排序\n'
                  '插入排序（insertion sort）是一种简单的排序算法，它的工作原理与手动整理一副牌的过程非常相似。\n'
                  '具体来说，我们在未排序区间选择一个基准元素，将该元素与其左侧已排序区间的元素逐一比较大小，并将\n'
                  '该元素插入到正确的位置。')
CLAIM_INSERTION = ('插入排序是一种简单的排序算法，它的工作原理与手动整理一副牌的过程非常相似：'
                   '在未排序区间选择一个基准元素，将该元素与其左侧已排序区间的元素逐一比较大小，'
                   '并将该元素插入到正确位置 [4]。')
CLAIM_BUBBLE = '在引入flag 优化后，最佳时间复杂度可达到O(n) [2]。'


class TestA1EvidenceAnchor(unittest.TestCase):
    def setUp(self):
        self.content = CHUNK_256_HEAD + ('# 冒泡排序特性说明\n' * 12) + CHUNK_256_TAIL
        self.tail_start = self.content.index('插入排序（insertion sort）')

    def test_anchor_points_at_insertion_sort_not_chunk_start(self):
        a = find_anchor(CLAIM_INSERTION, self.content, 4)
        self.assertEqual(a.status, 'matched')
        self.assertIsNotNone(a.anchor_text)
        self.assertIn('插入排序（insertion sort）', a.anchor_text)
        self.assertIn('基准元素', a.anchor_text)
        self.assertGreaterEqual(a.anchor_char_start, self.tail_start - 20)
        self.assertEqual(self.content[a.anchor_char_start:a.anchor_char_end], a.anchor_text)
        self.assertNotIn('冒泡排序（标志优化）', a.anchor_text)

    def test_same_chunk_bubble_claim_stays_in_bubble_part(self):
        content = CHUNK_256_HEAD + ('在引入flag 优化后，最佳时间复杂度可达到𝑂(𝑛) 。\n'
                                    '‧ 稳定排序：由于在“冒泡”中遇到相等元素不交换。\n') + CHUNK_256_TAIL
        a = find_anchor(CLAIM_BUBBLE, content, 2)
        self.assertEqual(a.status, 'matched')
        self.assertIn('flag 优化', a.anchor_text)
        self.assertLess(a.anchor_char_start, content.index('插入排序（insertion sort）'))

    def test_no_claim_or_no_reliable_match_is_explicit_fallback(self):
        for answer, content, idx in (('没有引用编号', self.content, 4),
                                    ('完全无关的量子纠缠与拓扑相变 [4]', self.content, 4),
                                    (CLAIM_INSERTION, '', 4)):
            a = find_anchor(answer, content, idx)
            self.assertEqual(a.status, 'fallback')
            self.assertIsNone(a.anchor_text)
            self.assertIsNone(a.anchor_page)
            self.assertIsNone(a.anchor_char_start)
        self.assertEqual(AnchorResult('fallback', None, None, None, None).as_columns()['anchor_status'],
                         'fallback')

    def test_real_page_intervals_and_honest_fallback_hint(self):
        intervals = [(0, 152234, None), (152234, 152394, 216), (152394, 153014, 217)]
        self.assertEqual(page_for_local_offset(intervals, 152234, 0), 216)
        self.assertEqual(page_for_local_offset(intervals, 152234, 538), 217)
        self.assertIsNone(page_for_local_offset([], 152234, 538))
        self.assertIn('216', page_hint(216, 217))
        self.assertIn('217', page_hint(216, 217))
        self.assertIn('TXT', page_hint(None, None))

    def test_migration_and_routes_contract(self):
        migration = (ROOT / 'backend/alembic/versions/0003_message_sources_anchor.py').read_text(encoding='utf-8')
        for col in ('anchor_text', 'anchor_page', 'anchor_char_start', 'anchor_char_end',
                    'anchor_status'):
            self.assertIn(col, migration)
        routes = (ROOT / 'backend/app/api/routes.py').read_text(encoding='utf-8')
        self.assertIn('@router.post("/chat/stream")', routes)
        self.assertIn('page_hint', routes)
        self.assertIn('pdf_page = (anchor["anchor_page"]', routes)  # anchor page wins
        self.assertIn('f"/sources/{source_id}/file#page={pdf_page}"', routes)
        self.assertIn('@router.post("/chat")', routes)  # original endpoint kept
        panel = (ROOT / 'web/src/components/SourcePanel.vue').read_text(encoding='utf-8')
        # Python offsets are CODE POINTS; JS String.slice is UTF-16 code units.
        # Textbook chunks contain astral chars (𝑂/𝑛), so slicing must align.
        self.assertIn('Array.from(', panel)
        self.assertIn('chars.slice(d.anchor_char_start, d.anchor_char_end)', panel)
        self.assertNotIn('text.slice(d.anchor_char_start, d.anchor_char_end)', panel)


class TestA2DeltaSanitizer(unittest.TestCase):
    def test_allowed_and_invalid_citation_numbers(self):
        s = DeltaSanitizer({1, 2, 3, 4, 5})
        out = s.feed('依据教材 [4]，不要看 [99]。') + s.flush()
        self.assertIn('[4]', out)
        self.assertNotIn('[99]', out)
        self.assertEqual(s.invalid_indices, [99])

    def test_bracket_fragment_buffered_across_deltas(self):
        s = DeltaSanitizer({1, 5})
        out = s.feed('数组 [5, 3] 与引用 [') + s.feed('1] 结束') + s.flush()
        self.assertIn('[5, 3]', out)      # literal array is preserved
        self.assertIn('[1]', out)          # complete citation across deltas
        self.assertNotIn('[[', out)

    def test_invalid_fragment_split_across_deltas_is_removed(self):
        s = DeltaSanitizer({1})
        out = s.feed('无效 [9') + s.feed('9] 结束') + s.flush()
        self.assertNotIn('[99]', out)
        self.assertEqual(s.invalid_indices, [99])

    def test_marker_never_flashes_and_is_reported(self):
        s = DeltaSanitizer({1})
        pieces = ['INSUFFICIENT', '_', 'EVIDENCE']
        out = ''.join(s.feed(p) for p in pieces) + s.flush()
        self.assertEqual(out, '')
        self.assertTrue(s.is_marker)

    def test_non_marker_prefix_is_released_immediately(self):
        s = DeltaSanitizer({1})
        out = s.feed('根据') + s.feed('本次课程资料 [1]') + s.flush()
        self.assertEqual(out, '根据本次课程资料 [1]')
        self.assertFalse(s.is_marker)


class FakeGenerationStream:
    """Stub of the real GenerationStream iterator contract (control-flow only)."""

    def __init__(self, result: GenerationResult, pieces=None, error=None):
        self.result = result
        self.pieces = pieces or ['根据本次', '课程资料整理 [1]']
        self.error = error
        self.delta_count = 0

    def __iter__(self):
        for piece in self.pieces:
            if self.error:
                raise self.error
            self.delta_count += 1
            yield piece
        # .result is set in the constructor so chat.py can read it after the loop


class StreamingProvider(StubGenerationProvider):
    def __init__(self, result=None, pieces=None, error=None):
        super().__init__(result)
        self.stream_result = result or generation_result('根据本次课程资料整理 [1]')
        self.pieces, self.error = pieces, error
        self.stream_calls = 0
        self.enable_thinking_kw = None

    def generate_stream(self, messages, prompt_version, *, enable_thinking=None):
        self.stream_calls += 1
        self.enable_thinking_kw = enable_thinking
        return FakeGenerationStream(self.stream_result, self.pieces, self.error)

    def generate(self, messages, prompt_version):
        self.calls += 1
        raise AssertionError('non-streaming generate() must NOT be used by /chat/stream')


class TestA2StreamTurnEvents(unittest.TestCase):
    def _run(self, provider, *, stream=True):
        conn = FakeConn(default_handler)
        engine = FakeEngine(conn)
        with patch.object(chat, 'check_current_versions', return_value=OkGuard()), \
             patch.object(chat, 'build_provider',
                          return_value=type('E', (), {'embed': lambda self, texts: embedding_result(settings(), response_model='model-a')})()), \
             patch.object(chat, 'build_generation_provider', return_value=provider), \
             patch.object(chat, 'retrieve', return_value=[chunk()]):
            events = list(chat.ask_stream(engine, settings(), course_code='DS2026',
                                          question='中序遍历是什么？', stream=stream))
        return events, conn

    def test_meta_stage_delta_final_sequence_and_single_completion(self):
        provider = StreamingProvider()
        events, conn = self._run(provider)
        names = [e['event'] for e in events]
        self.assertEqual(names[0], 'meta')
        self.assertIn('stage', names)
        self.assertIn('delta', names)
        self.assertEqual(names[-1], 'final')
        self.assertEqual(provider.stream_calls, 1)
        self.assertEqual(provider.calls, 0)
        delta_text = ''.join(e['data']['text'] for e in events if e['event'] == 'delta')
        self.assertNotIn('INSUFFICIENT_EVIDENCE', delta_text)
        self.assertNotIn('[99]', delta_text)
        final = events[-1]['data']
        self.assertEqual(final['status'], 'completed')
        self.assertEqual(final['answer'], '根据本次课程资料整理 [1]')
        self.assertEqual(len(final['sources']), 1)
        # completed only after generation + citation validation, in _finalize
        completed = [c for c, _ in conn.calls if 'INSERT INTO message_sources' in ' '.join(c.split())]
        self.assertEqual(len(completed), 1)
        self.assertIn('anchor_status', ' '.join(completed[0].split()))

    def test_stream_failure_is_error_event_and_failed_turn_never_completed(self):
        provider = StreamingProvider(error=ProviderError('GENERATION_FAILED: stream HTTPError'))
        events, conn = self._run(provider)
        self.assertEqual(events[-1]['event'], 'error')
        self.assertEqual(events[-1]['data']['status'], 'failed')
        self.assertTrue(events[-1]['data']['retryable'])
        self.assertTrue(conn.matching("UPDATE messages SET status='failed'"))
        self.assertFalse(conn.matching('INSERT INTO message_sources'))

    def test_ask_still_uses_non_streaming_provider(self):
        conn = FakeConn(default_handler)
        engine = FakeEngine(conn)
        provider = StubGenerationProvider(generation_result('答案 [1]'))
        with patch.object(chat, 'check_current_versions', return_value=OkGuard()), \
             patch.object(chat, 'build_provider',
                          return_value=type('E', (), {'embed': lambda self, texts: embedding_result(settings(), response_model='model-a')})()), \
             patch.object(chat, 'build_generation_provider', return_value=provider), \
             patch.object(chat, 'retrieve', return_value=[chunk()]):
            out = chat.ask(engine, settings(), course_code='DS2026', question='中序遍历是什么？')
        self.assertEqual(out['status'], 'completed')
        self.assertEqual(provider.calls, 1)


if __name__ == '__main__':
    unittest.main()
