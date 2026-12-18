import { test } from 'node:test'
import assert from 'node:assert/strict'
import { analysisChoice, rememberAnalysis, renameLocalBook } from '../src/book.js'
import { modelStatus, taskLabels } from '../src/taskModels.js'
import {
  analysisConsent,
  hasAnalysisWork,
  matchesRecheck,
  matchesReview,
  reviewConsent,
  reviewOptions,
  reviewRange,
  reviewSummary,
  reviewDecisions,
  validRecheckBudget,
} from '../src/storyReview.js'

test('incremental rechecks require an explicit matching model and independent request limit', () => {
  const choice = { model: 'reader' }
  const plan = { pending: 3, chapters: [2, 3, 4], model: 'reader', budget: 5, max_calls: 5 }
  assert.ok(matchesRecheck(0, choice, undefined))
  assert.ok(matchesRecheck(0, choice, { ...plan, budget: 0, max_calls: 0 }))
  assert.equal(matchesRecheck(0, choice, plan), false)
  assert.equal(matchesRecheck(5, choice, undefined), false)
  assert.equal(matchesRecheck(5, choice, { ...plan, model: 'changed' }), false)
  assert.equal(matchesRecheck(5, choice, { ...plan, max_calls: 6 }), false)
  assert.equal(matchesRecheck(5, choice, { ...plan, budget: 4 }), false)
  assert.ok(matchesRecheck(5, choice, plan))
  for (const n of [1, 5, 100]) assert.ok(validRecheckBudget(n))
  for (const n of [null, '', '5', -1, 0, 2.5, 101, Infinity]) assert.equal(validRecheckBudget(n), false)
})

test('only enabled, nonempty rechecks start independently and consent covers later changes', () => {
  const recheck = { pending: 3, model: 'reader', budget: 5, max_calls: 5 }
  const plan = { calls: 0, resume_drafts: 0, recheck, review: { max_calls: 0 } }
  assert.equal(hasAnalysisWork(plan), true)
  assert.equal(hasAnalysisWork({ ...plan, recheck: { ...recheck, pending: 0 } }), false)
  const off = { ...plan, recheck: { ...recheck, budget: 0, max_calls: 0 } }
  assert.equal(hasAnalysisWork(off), false)
  const analysis = { name: '分析组', recipient: 'https://read.example' }
  const message = analysisConsent('原书', plan, analysis)
  assert.match(message, /增量复核.*原书.*原文片段.*本章记忆.*前文证据.*分析组.*reader.*read.example/)
  assert.match(message, /3 章.*运行期间.*5 次复核请求.*待审草稿.*原有记忆和译文/)
  assert.doesNotMatch(message, /基础请求|审核请求/)
  const mixed = { ...plan, calls: 3, characters: 2000, chapters: 3, model: 'reader', max_attempts: 21 }
  const combined = analysisConsent('原书', { ...mixed, recheck: { ...recheck, pending: 0 } }, analysis)
  assert.match(combined, /21 次/)
  assert.match(combined, /待复核 0 章.*5 次复核请求/)
  assert.doesNotMatch(analysisConsent('原书', { ...mixed, recheck: off.recheck }, analysis), /复核请求/)
})

test('resume-only plans offer the remaining review without resending chapters for extraction', () => {
  assert.equal(hasAnalysisWork(null), false)
  assert.equal(hasAnalysisWork({ calls: 0 }), false)
  assert.equal(hasAnalysisWork({ calls: 1 }), true)
  const plan = {
    calls: 0,
    chapters: 0,
    resume_drafts: 9,
    resume_chapters: 2,
    review: { mode: 'smart', model: 'reviewer', max_calls: 14 },
  }
  assert.equal(hasAnalysisWork(plan), true)
  const analysis = { name: '分析组', recipient: 'https://read.example' }
  const review = { name: '审核组', recipient: 'https://review.example' }
  const note = analysisConsent('原书', plan, analysis, review)
  assert.match(note, /原书.*2 章.*9 条/)
  assert.match(note, /审核组.*reviewer.*review.example/)
  assert.match(note, /14 次审核请求/)
  assert.doesNotMatch(note, /分析组|read.example|中文原文/)
  const mixed = { ...plan, calls: 3, chapters: 3, characters: 2000, model: 'reader', max_attempts: 21 }
  const both = analysisConsent('原书', mixed, analysis, review)
  assert.match(both, /分析组.*reader.*read.example.*21 次/)
  assert.match(both, /9 条未审草稿/)
  assert.match(both, /14 次审核请求/)
})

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
    const organizer = { profile_id: 'backup', model: 'c' }
    rememberAnalysis('甲', reader)
    rememberAnalysis('甲', { ...reviewer, api_key: 'secret', consent: true, mode: 'full' }, 'review')
    rememberAnalysis('甲', organizer, 'organize')
    assert.equal(values.get('novelkit:analysis-model:甲'), JSON.stringify(reader))
    assert.equal(values.get('novelkit:review-model:甲'), JSON.stringify(reviewer))
    assert.equal(analysisChoice('乙', 'review'), undefined)
    renameLocalBook('甲', '新书')
    assert.deepEqual(analysisChoice('新书'), reader)
    assert.deepEqual(analysisChoice('新书', 'review'), reviewer)
    assert.deepEqual(analysisChoice('新书', 'organize'), organizer)
    assert.equal(analysisChoice('甲', 'organize'), undefined)
    assert.equal(analysisChoice('甲', 'review'), undefined)
  } finally {
    delete globalThis.localStorage
  }
})

test('organization requires distinct consent for approved memories, not a draft selection', () => {
  const choice = { profile_id: 'saved', model: 'organizer' }
  const plan = { mode: 'organize', model: 'organizer', groups: 6, max_calls: 12 }
  assert.ok(matchesReview('organize', choice, plan))
  assert.equal(matchesReview('full', choice, plan), false)
  const consent = reviewConsent(plan, { name: '分组', recipient: 'https://review.example' })
  for (const word of [
    '分组',
    'organizer',
    'https://review.example',
    '6 个主题',
    '已确认记忆',
    '原文引句',
    '补充证据',
    '人工确认',
    '整批撤销',
    '12 次请求',
  ])
    assert.ok(consent.includes(word))
  assert.doesNotMatch(consent, /草稿|全自动审核|任意章节|undefined/)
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
  for (const decision of ['correct', 'separate', 'update', 'append', 'archive']) {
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

test('both automated review entry points disclose cross-chapter access and its own query budget', () => {
  const group = { name: '审核组', recipient: 'https://review.example' }
  const base = {
    calls: 1,
    chapters: 1,
    characters: 302,
    model: 'reader',
    max_attempts: 7,
    memory_chars: 6000,
  }
  for (const mode of ['smart', 'full']) {
    const review = { mode, model: 'reviewer', max_calls: 14, memory_chars: 24000 }
    const message = reviewConsent(review, group)
    assert.match(message, /可检索本书任意章节的原文，含后文/)
    assert.match(message, /每批查证最多返回 24,000 个字符/)
    assert.match(message, /14 次审核请求/)
    assert.ok(analysisConsent('书', { ...base, review }, group, group).includes(message))
    assert.match(reviewConsent({ ...review, memory_chars: 9300 }, group), /9,300/)
    assert.doesNotMatch(
      reviewConsent({ ...review, memory_chars: undefined }, group),
      /undefined|查证最多/,
    )
  }
  assert.doesNotMatch(analysisConsent('书', base, group), /任意章节|每批查证/)
})
