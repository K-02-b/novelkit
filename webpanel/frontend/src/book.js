import { transferBookPreferences } from './preferences.js'

export function chapterTitle(n) {
  return Number(n) === 0 ? '简介' : `第 ${n} 章`
}
export function bookRoute(work, name = 'reader', num) {
  return { name, params: { work, ...(['reader', 'edit'].includes(name) && { num: num ?? '' }) } }
}
export function lastChapterKey(work) {
  return 'novelkit:last-chapter:' + work
}
export const translationKinds = ['translate', 'retranslate', 'refine']
const modelStages = [
  ...translationKinds,
  'analysis',
  'review',
  'organize',
  'character',
  'term',
  'plan-review-character',
  'plan-review-term',
]
export const modelKey = (work, stage) => 'novelkit:' + stage + '-model:' + work
export function analysisChoice(work, stage = 'analysis') {
  try {
    const { profile_id, model } = JSON.parse(localStorage.getItem(modelKey(work, stage)) || '{}')
    if (typeof profile_id === 'string' && typeof model === 'string') return { profile_id, model }
  } catch {
    /* Ignore invalid or unavailable local preferences. */
  }
}
export function rememberAnalysis(work, choice, stage = 'analysis') {
  try {
    if (choice) {
      const { profile_id, model } = choice
      localStorage.setItem(modelKey(work, stage), JSON.stringify({ profile_id, model }))
    } else localStorage.removeItem(modelKey(work, stage))
  } catch {
    /* The current selection still works without browser storage. */
  }
}
const recentKey = 'novelkit:recent-work'
export function recentWork() {
  try {
    return localStorage.getItem(recentKey)
  } catch {
    return null
  }
}
export function remember(work, num) {
  try {
    if (num == null) {
      localStorage.removeItem(lastChapterKey(work))
      if (recentWork() === work) localStorage.removeItem(recentKey)
    } else {
      localStorage.setItem(lastChapterKey(work), String(num))
      localStorage.setItem(recentKey, work)
    }
  } catch {
    /* optional */
  }
}
export function lastChapter(work) {
  try {
    const v = localStorage.getItem(lastChapterKey(work))
    if (v !== null && /^\d+$/.test(v)) return Number(v)
  } catch {
    /* optional */
  }
  return null
}
export function draftPrefix(work) {
  return 'novelkit:draft:' + encodeURIComponent(work) + ':'
}
function transferPreferences(oldName, newName) {
  for (const stage of modelStages) {
    if (newName) rememberAnalysis(newName, analysisChoice(oldName, stage), stage)
    rememberAnalysis(oldName, null, stage)
  }
  transferBookPreferences(oldName, newName)
}
export function forgetLocalBook(work) {
  remember(work, null)
  transferPreferences(work)
}
export function renameLocalBook(oldName, newName) {
  if (oldName === newName) return
  transferPreferences(oldName, newName)
  try {
    const chapter = lastChapter(oldName)
    if (chapter != null) localStorage.setItem(lastChapterKey(newName), String(chapter))
    else localStorage.removeItem(lastChapterKey(newName))
    if (recentWork() === oldName) localStorage.setItem(recentKey, newName)
    localStorage.removeItem(lastChapterKey(oldName))
  } catch {
    /* Browser storage is optional. */
  }
  // Returning to the shelf can leave editor drafts in this tab. Do not
  // overwrite a draft already stored under the destination book's name.
  try {
    const prefix = draftPrefix(oldName)
    for (const key of Object.keys(sessionStorage)) {
      if (!key.startsWith(prefix)) continue
      const next = draftPrefix(newName) + key.slice(prefix.length)
      if (sessionStorage.getItem(next) !== null) continue
      sessionStorage.setItem(next, sessionStorage.getItem(key))
      sessionStorage.removeItem(key)
    }
  } catch {
    /* Keep the original if the browser cannot write the copy. */
  }
}
export function initialChapter(numbers, requested, remembered) {
  if (requested != null && requested !== '' && numbers.includes(Number(requested)))
    return Number(requested)
  if (numbers.includes(remembered)) return remembered
  return numbers.includes(0) ? 0 : numbers[0]
}
export function percent(work) {
  return work.chapters ? Math.round((100 * (work.chapters - work.pending)) / work.chapters) : 0
}
export const categories = {
  fixed_terms: '固定术语',
  contextual_terms: '语境术语',
  aesthetic_sentences: '美学表达',
  cultural_nuances: '文化虚指',
}

export const scopes = { work: '整本书', chapter: '章节', global: '全局' }
export function termRows(entry) {
  const { value, chapter } = entry
  const pairs = typeof value === 'object' && value !== null ? Object.entries(value) : [['', value]]
  return pairs.map(([context, translation]) => {
    const origin = entry.sources?.[context] ?? chapter
    const scope = origin === -1 ? 'global' : origin === -2 ? 'work' : 'chapter'
    return { ...entry, chapter: origin, scope, context, translation }
  })
}
export function glossaryRows(data, chapter) {
  return Object.keys(categories).flatMap((category) =>
    Object.entries(data?.[category] || {}).flatMap(([term, info]) => {
      const entry = chapter === undefined ? info : { chapter, value: info }
      return termRows({ category, term, ...entry })
    }),
  )
}
export function suggestedSelection(scan) {
  return scan.items
    .filter(
      (i) =>
        !i.empty &&
        !i.toc &&
        !i.extra &&
        i.index >= scan.suggested_body_start &&
        i.index !== scan.suggested_intro,
    )
    .map((i) => i.index)
}

export function isPending(chapter) {
  return chapter.has_origin && !chapter.has_translated
}

// Wrap to skipped earlier chapters, without ever offering the current chapter.
export function nextPending(chapters, current) {
  const waiting = chapters.filter((c) => c.num !== current && isPending(c))
  return (waiting.find((c) => c.num > current) || waiting[0])?.num
}

export function chapterMatches(chapters, filter, query) {
  const q = query.normalize('NFKC').replace(/\s+/g, '')
  return chapters.filter((c) => {
    if (filter === 'pending' && !isPending(c)) return false
    if (filter === 'translated' && !c.has_translated) return false
    return String(c.num).includes(q) || chapterTitle(c.num).replaceAll(' ', '').includes(q)
  })
}

// Compare by source span, not by English sentence. Repeated English and merged
// paragraphs are common. Don't attribute an earlier translation to a new span.
export function rowChanges(previous, current) {
  const changes = new Map()
  function spans(rows) {
    let source = 0
    let orphan = 0
    return rows.map(({ zh_parts, en_parts }) => {
      const length = zh_parts.length
      const key = [source, length, length ? 0 : ++orphan].join('/')
      source += length
      if (length) orphan = 0
      return [key, en_parts.join('\n')]
    })
  }
  const before = new Map(spans(previous))
  spans(current).forEach(([key, text], index) => {
    if (before.get(key) !== text) changes.set(index + 1, before.get(key))
  })
  return changes
}
