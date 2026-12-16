import { test } from 'node:test'
import assert from 'node:assert/strict'
import { analysisChoice, rememberAnalysis, renameLocalBook } from '../src/book.js'
import { modelStatus, taskLabels } from '../src/taskModels.js'
import {
  matchesReview,
  reviewConsent,
  reviewOptions,
  reviewRange,
  reviewSummary,
  reviewDecisions,
} from '../src/storyReview.js'

test('review selection is independent of extraction and stores no key or consent', () => {
  const values = new Map()
  globalThis.localStorage = {
    getItem: (k) => values.get(k) ?? null,
    setItem: (k, v) => values.set(k, String(v)),
    removeItem: (k) => values.delete(k),
  }
  try {
    const reader = { profile_id: 'active', model: 'a' }
    const reviewer = { profile_id: 'backup', model: 'b' }
    rememberAnalysis('甲', reader)
    rememberAnalysis('甲', { ...reviewer, api_key: 'secret', consent: true, mode: 'full' }, 'review')
    assert.equal(values.get('novelkit:analysis-model:甲'), JSON.stringify(reader))
    assert.equal(values.get('novelkit:review-model:甲'), JSON.stringify(reviewer))
    assert.equal(analysisChoice('乙', 'review'), undefined)
    renameLocalBook('甲', '新书')
    assert.deepEqual(analysisChoice('新书'), reader)
    assert.deepEqual(analysisChoice('新书', 'review'), reviewer)
    assert.equal(analysisChoice('甲', 'review'), undefined)
  } finally {
    delete globalThis.localStorage
  }
})

test('only automatic modes include reviewer options, with an explicit recipient and request bound', () => {
  const choice = { profile_id: 'p', model: 'reviewer', api_key: 'secret' }
  assert.deepEqual(reviewOptions('manual', choice), {})
  for (const mode of ['smart', 'full']) {
    const { review } = reviewOptions(mode, choice)
    assert.deepEqual(review, { mode, profile_id: 'p', model: 'reviewer' })
    const note = reviewConsent(
      { ...review, max_calls: 14 },
      { name: '审核组', recipient: 'https://api.example' },
    )
    for (const token of [
      '审核组',
      'https://api.example',
      'reviewer',
      '相关记忆',
      '14',
      '费用',
      '用于翻译',
    ])
      assert.ok(note.includes(token))
    assert.ok(!note.includes('secret'))
  }
  assert.equal(taskLabels.review, '审核')
  assert.match(
    modelStatus(
      { models: ['reviewer'], capabilities: { reviewer: { text_output: false } } },
      choice,
      'review',
    ).error,
    /审核/,
  )
})

test('empty selections and invalid ranges never expand the review to all chapters', () => {
  assert.deepEqual(reviewRange('all', [], 1, 2), {})
  assert.deepEqual(reviewRange('range', [], 0, 3), { start: 0, end: 3 })
  assert.equal(reviewRange('range', [], 3, 2), null)
  assert.equal(reviewRange('range', [], '', 2), null)
  assert.equal(reviewRange('selected', []), null)
  assert.equal(reviewRange('invalid', []), null)
  const ids = ['x', 'y']
  const range = reviewRange('selected', ids)
  ids.pop()
  assert.deepEqual(range, { ids: ['x', 'y'] })
})

test('manual extraction cannot silently run a reviewer and automatic review must have a bounded plan', () => {
  const choice = { model: 'reviewer' }
  const plan = { ...choice, mode: 'smart', max_calls: 12 }
  assert.ok(matchesReview('manual', choice, undefined))
  assert.ok(matchesReview('smart', choice, plan))
  assert.equal(matchesReview('manual', choice, plan), false)
  assert.equal(matchesReview('full', choice, plan), false)
  assert.equal(matchesReview('smart', choice, undefined), false)
  assert.equal(matchesReview('smart', choice, { ...plan, model: 'changed' }), false)
  for (const max_calls of [undefined, null, -1, 1.1, Infinity]) {
    assert.equal(matchesReview('smart', choice, { ...plan, max_calls }), false)
  }
})

test('smart and full previews state their respective permissions and risks', () => {
  const consent = (mode) =>
    reviewConsent(
      { mode, model: 'reviewer', max_calls: 28 },
      { name: '审核组', recipient: 'https://api.example' },
    )
  const smart = consent('smart')
  assert.match(smart, /智能审核/)
  assert.match(smart, /概括/)
  assert.match(smart, /冲突留给人工/)
  assert.doesNotMatch(smart, /修正草稿|标记失效/)
  const full = consent('full')
  for (const token of [
    '全自动审核',
    '查证上下文',
    '修正草稿',
    '更新',
    '补充',
    '标记失效',
    '误判',
    '28',
    '费用',
  ]) {
    assert.ok(full.includes(token))
  }
})

test('automatic handling counts all actions, including corrections and version changes', () => {
  const summary = reviewSummary({
    count: 10,
    pending: 2,
    approved: 2,
    rejected: 1,
    merged: 1,
    corrected: 1,
    updated: 1,
    appended: 1,
    archived: 1,
  })
  assert.deepEqual(summary, {
    handled: 8,
    rate: '80%',
    details: ['通过 2', '忽略 1', '合并 1', '修正 1', '更新 1', '补充 1', '标记失效 1'],
  })
  for (const decision of ['correct', 'update', 'append', 'archive']) {
    assert.ok(reviewDecisions[decision]?.startsWith('AI '))
  }
})

test('old reviews need no backfill and small nonzero remainders stay visible', () => {
  assert.deepEqual(reviewSummary({ count: 10, approved: 1, pending: 9, merged: 0, rejected: 0 }), {
    handled: 1,
    rate: '10%',
    details: ['通过 1'],
  })
  assert.equal(reviewSummary({ count: 0, pending: 0 }).rate, '—')
  assert.equal(reviewSummary({ count: 3, pending: 1 }).rate, '66.7%')
  assert.equal(reviewSummary({ count: 3000, pending: 0 }).rate, '100%')
  assert.equal(reviewSummary({ count: 3000, pending: 1 }).rate, '>99.9%')
  assert.equal(reviewSummary({ count: 3000, pending: 2999 }).rate, '<0.1%')
  assert.equal(reviewSummary({ count: 3000, pending: 3000 }).rate, '0%')
})
