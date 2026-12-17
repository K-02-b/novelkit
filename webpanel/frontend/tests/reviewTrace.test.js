import { test } from 'node:test'
import assert from 'node:assert/strict'
import { reviewLocations, reviewLookup } from '../src/reviewTrace.js'

test('review history shows the exact source ranges and leaves gaps visible', () => {
  const locations = [
    { chapter: 36, paragraph: 56 },
    { chapter: 36, paragraph: 53 },
    { chapter: 35, paragraph: 54 },
    { chapter: 36, paragraph: 54 },
    { chapter: 36, paragraph: 53 },
    { chapter: 0, paragraph: 1 },
  ]
  assert.equal(
    reviewLocations(locations),
    '简介 · 第 1 段、第 35 章 · 第 54 段、第 36 章 · 第 53～54 段、第 36 章 · 第 56 段',
  )
  assert.equal(reviewLocations([]), '')
  assert.equal(locations[0].paragraph, 56)
})

test('review lookup status distinguishes automatic, semantic and fallback retrievals without query contents', () => {
  assert.equal(
    reviewLookup({ tool: 'search_rag', mode: 'lexical', hits: 3, query: 'private' }),
    '语义检索 · 回退到词语匹配 · 命中 3 处',
  )
  assert.equal(
    reviewLookup({ tool: 'auto_search', mode: 'automatic', hits: 0 }),
    '自动补查原文 · 未命中',
  )
  assert.equal(
    reviewLookup({ tool: 'auto_rag', mode: 'semantic', hits: 2 }),
    '自动补查相近段落 · 语义匹配 · 命中 2 处',
  )
  assert.match(reviewLookup({ tool: 'get_context', mode: 'limited', hits: 0 }), /达到查询上限/)
  assert.equal(
    reviewLookup({ tool: 'search_source', mode: 'through', hits: 2 }),
    '原文搜索 · 截至本章 · 命中 2 处',
  )
  assert.equal(
    reviewLookup({ tool: 'read_passage', mode: 'blocked', hits: 0 }),
    '按章段查阅 · 本轮不可查后文',
  )
})
