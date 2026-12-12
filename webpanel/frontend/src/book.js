export function chapterTitle(n) {
  return Number(n) === 0 ? '简介' : `第 ${n} 章`
}
export function bookRoute(work, name = 'reader', num) {
  return { name, params: { work, ...(name !== 'glossary' && { num: num ?? '' }) } }
}
export function lastChapterKey(work) {
  return 'novelkit:last-chapter:' + work
}
export function remember(work, num) {
  try {
    if (num == null) localStorage.removeItem(lastChapterKey(work))
    else localStorage.setItem(lastChapterKey(work), String(num))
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
