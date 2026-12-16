import { test } from 'node:test'
import assert from 'node:assert/strict'
import { effectScope } from 'vue'
import {
  bookRoute,
  analysisChoice,
  rememberAnalysis,
  initialChapter,
  glossaryRows,
  lastChapter,
  recentWork,
  chapterMatches,
  nextPending,
  rowChanges,
  remember,
  renameLocalBook,
  percent,
  suggestedSelection,
} from '../src/book.js'
import { workPath, useLoader, usePreference } from '../src/api.js'
import { englishText, cleanSelection, termMatcher, tokenize } from '../src/text.js'

test('opening a book honours an explicit chapter, then memory, then the introduction', () => {
  assert.equal(initialChapter([0, 2, 4], '0', 4), 0)
  assert.equal(initialChapter([0, 2, 4], undefined, 2), 2)
  assert.equal(initialChapter([1, 0, 4], '', 9), 0)
  assert.equal(initialChapter([9, 10], null, 0), 9)
  assert.equal(initialChapter([], null, null), undefined)
  assert.equal(bookRoute('书', 'edit', 0).params.num, 0)
  for (const name of ['glossary', 'cover', 'analysis']) {
    assert.deepEqual(bookRoute('雾 #1%', name, 3), { name, params: { work: '雾 #1%' } })
  }
})
test('store progress by book and preserve false preferences including RAG', () => {
  const data = new Map()
  globalThis.localStorage = {
    getItem: (k) => data.get(k) ?? null,
    setItem: (k, v) => data.set(k, String(v)),
    removeItem: (k) => data.delete(k),
  }
  remember('甲', 0)
  remember('乙', 3)
  assert.equal(recentWork(), '乙')
  assert.equal(lastChapter('甲'), 0)
  assert.equal(lastChapter('乙'), 3)
  remember('甲', null)
  assert.equal(lastChapter('甲'), null)
  assert.equal(recentWork(), '乙')
  remember('乙', null)
  assert.equal(recentWork(), null)
  usePreference('rag', true).value = false
  assert.equal(usePreference('rag', true).value, false)
  delete globalThis.localStorage
  assert.equal(usePreference('rag', true).value, true)
})
test('renaming a book keeps the introduction and does not promote an unrelated book', () => {
  const values = new Map()
  globalThis.localStorage = {
    getItem: (k) => values.get(k) ?? null,
    setItem: (k, v) => values.set(k, String(v)),
    removeItem: (k) => values.delete(k),
  }
  try {
    remember('甲', 0)
    remember('乙', 4)
    const choice = { profile_id: 'text', model: 'example' }
    rememberAnalysis('甲', { ...choice, api_key: 'private' })
    assert.equal(
      [...values.values()].some((v) => v.includes('private')),
      false,
    )
    renameLocalBook('甲', '改名甲')
    assert.deepEqual(analysisChoice('改名甲'), choice)
    assert.equal(analysisChoice('甲'), undefined)
    rememberAnalysis('改名甲', null)
    assert.equal(analysisChoice('改名甲'), undefined)
    assert.equal(lastChapter('改名甲'), 0)
    assert.equal(lastChapter('甲'), null)
    assert.equal(recentWork(), '乙')
    renameLocalBook('乙', '改名乙')
    assert.equal(recentWork(), '改名乙')
    assert.equal(lastChapter('改名乙'), 4)
  } finally {
    delete globalThis.localStorage
  }
})
test('encode Chinese names, spaces, percent, hash and query signs exactly once', () => {
  assert.equal(workPath('小说 #1%?', '/chapters'), '/api/works/%E5%B0%8F%E8%AF%B4%20%231%25%3F/chapters')
})
test('ignore late responses after navigation even if a fetch ignores its signal', async () => {
  const scope = effectScope()
  const loader = scope.run(useLoader)
  const reads = []
  let first
  const pending = loader.load(
    () =>
      new Promise((resolve) => {
        first = resolve
      }),
    (x) => reads.push(x),
  )
  await loader.load(
    async () => 'current',
    (x) => reads.push(x),
  )
  first('stale')
  await pending
  assert.deepEqual(reads, ['current'])
  const leaving = loader.load(
    async () => 'detached',
    (x) => reads.push(x),
  )
  scope.stop()
  await leaving
  assert.deepEqual(reads, ['current'])
})
test('empty books and books with orphan translations have bounded progress', () => {
  assert.equal(percent({ chapters: 0, pending: 0 }), 0)
  assert.equal(percent({ chapters: 2, pending: 1, translated: 3 }), 50)
})
test('each sense remembers its own source, including the introduction', () => {
  const items = glossaryRows({
    contextual_terms: {
      桥: {
        chapter: -2,
        value: { 地点: 'Bridge', 姓氏: 'Qiao', 设施: 'Footbridge' },
        sources: { 地点: -1, 姓氏: 0, 设施: -2 },
      },
    },
  })
  assert.deepEqual(
    items.map((v) => [v.context, v.chapter, v.scope]),
    [
      ['地点', -1, 'global'],
      ['姓氏', 0, 'chapter'],
      ['设施', -2, 'work'],
    ],
  )
})
test('suggested import excludes nav, blank pages, non-spine and intro', () => {
  const items = [{}, {}, { toc: true }, { empty: true }, { extra: true }, {}, {}].map((i, index) => ({
    index,
    ...i,
  }))
  assert.deepEqual(suggestedSelection({ items, suggested_intro: 1, suggested_body_start: 2 }), [5, 6])
})
const list = [
  { term: '灯', translations: ['light'] },
  { term: '灯塔', translations: ['lighthouse', 'Beacon (red)'] },
]
test('terms prefer long matches and do not match English fragments', () => {
  const matcher = termMatcher(list, [{ en_parts: ['The LIGHTHOUSE'] }])
  assert.equal(tokenize('灯塔', '', matcher.zh)[0].term.term, '灯塔')
  assert.equal(tokenize('LIGHTHOUSE', '', matcher.en)[0].term.term, '灯塔')
  assert.deepEqual(
    matcher.missing.map((t) => t.term),
    ['灯'],
  )
  assert.equal(tokenize('Beacon (red)', '', matcher.en)[0].term.term, '灯塔')
})
test('editing translations or terms invalidates the previous presence result', () => {
  const rows = [{ en_parts: ['No match.'] }]
  assert.equal(termMatcher(list, rows).missing.length, 2)
  rows[0].en_parts = ['A LIGHT.']
  assert.equal(termMatcher(list, rows).missing.length, 1)
  assert.equal(termMatcher([{ term: '光', translations: ['sunshine'] }], rows).missing.length, 1)
})
test('search is literal, case-insensitive, takes precedence and preserves original text', () => {
  const text = 'A+b. 灯塔 <b> A+B.'
  const chunks = tokenize(text, 'a+b.', termMatcher(list, []).zh)
  assert.equal(chunks.map((c) => c.text).join(''), text)
  assert.equal(chunks.filter((c) => c.hit).length, 2)
  assert.equal(chunks.find((c) => c.term).term.term, '灯塔')
  assert.equal(tokenize('灯塔', '灯塔', termMatcher(list, []).zh)[0].hit, true)
})
test('copy keeps duplicate paragraphs, not empty rows or decoration', () => {
  assert.equal(
    englishText([{ en_parts: ['Same.', 'Next.'] }, { en_parts: [] }, { en_parts: ['Same.'] }]),
    'Same.\n\nNext.\n\nSame.',
  )
  assert.equal(cleanSelection('  first \n\n   second   \n'), 'first\nsecond')
})

test('pending skips orphan translations, the current number and wraps to the intro', () => {
  const list = [0, 2, 4, 21, 105].map((num) => ({
    num,
    has_origin: num !== 4,
    has_translated: num === 2 || num === 4,
  }))
  assert.equal(nextPending(list, 2), 21)
  assert.equal(nextPending(list, 21), 105)
  assert.equal(nextPending(list, 105), 0)
  assert.equal(nextPending(list.slice(0, 3), 0), undefined)
  assert.deepEqual(
    chapterMatches(list, 'pending', '').map((c) => c.num),
    [0, 21, 105],
  )
  assert.deepEqual(chapterMatches(list, 'all', '第 ２１ 章'), [list[3]])
  assert.deepEqual(chapterMatches(list, 'translated', '４'), [list[2]])
  assert.deepEqual(chapterMatches(list, 'all', '简介'), [list[0]])
})
test('changes distinguish identical sentences and do not compare unrelated alignments', () => {
  const row = (zh, ...en) => ({ zh_parts: [...zh], en_parts: en })
  const before = [row('甲', 'A'), row('乙', 'B'), row('丙', 'A'), row('丁', 'D')]
  assert.deepEqual([...rowChanges(before, before)], [])
  assert.deepEqual(
    [...rowChanges(before, [before[0], row('乙', 'A'), before[2], before[3]])],
    [[2, 'B']],
  )
  assert.deepEqual([...rowChanges(before, [row('甲乙', 'AB'), before[2], before[3]])], [[1, undefined]])
  assert.deepEqual([...rowChanges([row('甲')], [row('甲', 'A')])], [[1, '']])
})
