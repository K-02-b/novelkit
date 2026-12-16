import { test } from 'node:test'
import assert from 'node:assert/strict'
import { analysisChoice, rememberAnalysis, renameLocalBook } from '../src/book.js'
import { modelStatus, taskLabels } from '../src/taskModels.js'
import { matchesReview, reviewConsent, reviewOptions, reviewRange } from '../src/storyReview.js'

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
