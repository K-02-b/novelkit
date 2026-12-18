import { chapterTitle } from './book.js'

const tools = {
  search_memory: '搜索剧情记忆',
  get_entity: '角色与状态',
  list_children: '记忆分支',
  get_memory: '记忆详情',
  get_history: '历史版本',
  get_relations: '关系与别名',
  get_evidence: '记忆引句',
  get_context: '本章上下文',
  search_source: '原文搜索',
  search_rag: '语义检索',
  read_passage: '按章段查阅',
  auto_context: '自动补查上下文',
  auto_search: '自动补查原文',
  auto_rag: '自动补查相近段落',
  followup: '疑难项复核',
  arbitrate: '冲突仲裁',
}
const modes = {
  semantic: '语义匹配',
  lexical: '回退到词语匹配',
  future: '后文',
  past: '前文',
  current: '本章',
  all: '全书',
  through: '截至本章',
  blocked: '本轮不可查后文',
  limited: '达到查询上限',
}

export function reviewLookup(event) {
  const label = tools[event.tool] || '查证'
  if (event.mode === 'blocked') return [label, modes.blocked].join(' · ')
  const result = event.hits > 0 ? `命中 ${event.hits} 处` : '未命中'
  return [label, modes[event.mode], result].filter(Boolean).join(' · ')
}

// Merge adjacent paragraph numbers only. Never imply that gaps were inspected.
export function reviewLocations(locations) {
  const sorted = [...locations].sort((a, b) => a.chapter - b.chapter || a.paragraph - b.paragraph)
  const ranges = []
  for (const { chapter, paragraph } of sorted) {
    const last = ranges.at(-1)
    if (last?.chapter === chapter && paragraph <= last.end + 1) last.end = paragraph
    else ranges.push({ chapter, start: paragraph, end: paragraph })
  }
  return ranges
    .map(
      ({ chapter, start, end }) =>
        `${chapterTitle(chapter)} · 第 ${start === end ? start : start + '～' + end} 段`,
    )
    .join('、')
}
