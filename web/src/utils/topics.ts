/** Gate 6 A3: deterministic, explainable topic grouping for the history sidebar.
 *
 *  No LLM, no embeddings, no API change, no migration. The conversation title
 *  is the truncated FIRST question (written by the backend on the first /chat),
 *  so keyword matching on it is stable across refreshes. A placeholder title
 *  always lands in "其他" until the first question arrives.
 */
import type { Conversation } from '../api/types'

export const TOPIC_GROUPS = [
  '排序算法', '树与遍历', '复杂度分析', '线性结构',
  '复习与考试', '课程资料使用', '其他',
] as const
export type TopicGroup = typeof TOPIC_GROUPS[number]

const RULES: ReadonlyArray<{ group: TopicGroup; words: readonly string[] }> = [
  { group: '排序算法', words: ['排序', '冒泡', '插入', '选择', '归并', '快速', '堆', '基数', 'sort'] },
  { group: '树与遍历', words: ['二叉树', '中序', '前序', '后序', '遍历', '二叉搜索树', 'bst'] },
  { group: '复杂度分析', words: ['大o', '大o', '时间复杂度', '空间复杂度', '渐近', '复杂度', 'big-o'] },
  { group: '线性结构', words: ['数组', '链表', '栈', '队列', '哈希', 'array', 'list'] },
  { group: '复习与考试', words: ['期末', '复习', '考试', '重点', '范围', '题型', '分值', '补考'] },
  { group: '课程资料使用', words: ['pdf', 'txt', '页码', '引用', '来源', '课件'] },
]

export function topicOf(conv: Conversation): TopicGroup {
  if (conv.title_source === 'placeholder' || !conv.title) return '其他'
  const text = conv.title.toLowerCase()
  for (const rule of RULES) {
    if (rule.words.some((word) => text.includes(word))) return rule.group
  }
  return '其他'
}

export interface ConvGroup { label: string; items: Conversation[] }

export function groupConversations(items: Conversation[], mode: 'topic' | 'time',
                                   today: string = new Date().toDateString()): ConvGroup[] {
  if (mode === 'time') {
    const recent: Conversation[] = []
    const older: Conversation[] = []
    for (const c of items) {
      (new Date(c.updated_at).toDateString() === today ? recent : older).push(c)
    }
    return [{ label: '今天', items: recent }, { label: '更早', items: older }]
      .filter((g) => g.items.length)
  }
  const byTopic = new Map<TopicGroup, Conversation[]>()
  for (const c of items) {
    const key = topicOf(c)
    const bucket = byTopic.get(key) || []
    bucket.push(c)              // input is already sorted by updated_at DESC
    byTopic.set(key, bucket)
  }
  return TOPIC_GROUPS.map((label) => ({ label, items: byTopic.get(label) || [] }))
    .filter((g) => g.items.length)
}
