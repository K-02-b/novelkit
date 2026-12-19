import { test } from 'node:test'
import { nextTick, ref } from 'vue'
import { usePlanSelection } from '../src/usePlanSelection.js'
import assert from 'node:assert/strict'
import { analysisChoice, rememberAnalysis, renameLocalBook } from '../src/book.js'
import {
  editPlan,
  matchingPlans,
  matchesEstimate,
  matchesPlanReview,
  planReviewConsent,
  planReviewOptions,
  planReviewStats,
  resumableReview,
  names,
  newRule,
  nextRule,
  planningConsent,
  planningOptions,
  planValues,
  ruleRange,
} from '../src/planning.js'

test('planning saves only the group and model, independent of extraction and review', (t) => {
  const data = new Map()
  globalThis.localStorage = {
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: (key) => data.delete(key),
  }
  t.after(() => delete globalThis.localStorage)
  const stages = ['character', 'term', 'analysis', 'review', 'plan-review-character', 'plan-review-term']
  for (const kind of stages)
    rememberAnalysis(
      '甲',
      { model: kind, profile_id: kind + '组合', consent: true, api_key: 'secret' },
      kind,
    )
  renameLocalBook('甲', '乙')
  for (const kind of stages) {
    assert.equal(analysisChoice('甲', kind), undefined)
    assert.deepEqual(analysisChoice('乙', kind), { model: kind, profile_id: kind + '组合' })
  }
  assert.ok(!JSON.stringify([...data.values()]).includes('secret'))
})

test('planning estimate and consent identify the target model, price ceiling, and audit authority', () => {
  assert.deepEqual(names(' 夏尔、夏尔 ,\n 九爷 ，'), ['夏尔', '九爷'])
  const options = planningOptions(
    'character',
    { profile_id: 'p', model: 'text', api_key: 'secret' },
    'rev',
    '夏尔',
    false,
    'manual',
  )
  assert.deepEqual(options, {
    kind: 'character',
    profile_id: 'p',
    model: 'text',
    profile_version: 'rev',
    targets: ['夏尔'],
    force: false,
  })
  const plan = {
    kind: 'character',
    model: 'text',
    version: 'snapshot',
    calls: 2,
    max_calls: 16,
    audit: false,
  }
  assert.equal(matchesEstimate(options, plan), true)
  for (const override of [
    { model: 'other' },
    { kind: 'other' },
    { audit: true },
    { review: { mode: 'smart', model: 'text', max_calls: 1 } },
    { version: '' },
    { max_calls: 1 },
    { calls: -1 },
  ])
    assert.equal(matchesEstimate(options, { ...plan, ...override }), false)
  const group = { name: '组', recipient: 'example.test', protocol: 'codex' }
  const prompt = planningConsent('甲', plan, group)
  for (const detail of [
    '甲',
    '人物全局分析',
    'text',
    'example.test',
    '最多 16 次',
    'Codex',
    '仅保存为待审核',
  ])
    assert.ok(prompt.includes(detail))
  assert.doesNotMatch(prompt, /自动确认|智能审核|全自动审核/)
  const termNotice = planningConsent('甲', { ...plan, kind: 'term' }, group)
  assert.match(termNotice, /术语审定/)
  assert.match(termNotice, /术语库译名和冲突记录/)
})

test('new plans have the same reviewer permissions as existing plans and one combined limit', () => {
  for (const kind of ['term', 'character']) {
    for (const mode of ['smart', 'full']) {
      const options = planningOptions(
        kind,
        { profile_id: 'p', model: 'writer' },
        'rev',
        '',
        true,
        mode,
        { profile_id: 'q', model: 'judge', api_key: 'secret' },
      )
      assert.deepEqual(options.review, { mode, profile_id: 'q', model: 'judge' })
      assert.ok(!('audit' in options))
      const review = { mode, model: 'judge', max_calls: 10 }
      const plan = { kind, model: 'writer', calls: 2, max_calls: 24, audit: false, version: 'v', review }
      assert.equal(matchesEstimate(options, plan), true)
      for (const override of [
        { audit: true },
        { review: undefined },
        { review: { ...review, mode: 'manual' } },
        { review: { ...review, model: 'writer' } },
        { review: { ...review, max_calls: -1 } },
        { review: { ...review, max_calls: 0 } },
        { review: { ...review, max_calls: 23 } },
      ])
        assert.equal(matchesEstimate(options, { ...plan, ...override }), false)
      const empty = { ...plan, calls: 0, max_calls: 0, review: { ...review, max_calls: 0 } }
      assert.equal(matchesEstimate(options, empty), true)
      const notice = planningConsent(
        '甲',
        plan,
        { name: '甲组', recipient: 'writer.test' },
        { name: '乙组', recipient: 'judge.test', protocol: 'codex' },
      )
      for (const detail of [
        '甲组',
        'writer.test',
        '乙组',
        'judge.test',
        'Codex',
        '仅处理本次新增',
        '审核最多 10 次',
        '合计最多 24 次',
      ])
        assert.ok(notice.includes(detail))
      if (mode === 'full') assert.match(notice, /全自动审核[\s\S]*记忆树[\s\S]*修正规则后确认或忽略/)
      else {
        assert.match(notice, /智能审核[\s\S]*自动确认/)
        assert.doesNotMatch(notice, /记忆树|修正规则/)
      }
    }
  }
})

test('term decisions retain meanings, alternatives and ordered chapter-specific translations', () => {
  const item = {
    kind: 'term',
    entity: '灵脉',
    context: '地理',
    truth: '地下能量网络',
    rules: [
      {
        start: 0,
        end: 8,
        translation: 'Vein',
        instruction: '暂不表明用途',
        scene: '',
        start_paragraph: null,
      },
    ],
    alternatives: [{ translation: 'Spirit Meridian', reason: '易联想到经络' }],
    entries: [{ translation: 'Old', locked: true }],
    blocked: '保留锁定译名',
    conflicts: [],
    status: 'pending',
  }
  const form = editPlan(item)
  form.rules.push(nextRule(form.rules[0]))
  form.rules[1].translation = 'Ley Line'
  form.alternatives[0].reason = '更适合经络'
  const values = planValues(form)
  assert.deepEqual(values.rules, [
    { start: 0, end: 8, translation: 'Vein', instruction: '暂不表明用途' },
    { start: 9, end: null, translation: 'Ley Line', instruction: '' },
  ])
  assert.equal(values.context, '地理')
  assert.equal(values.attribute, '地理')
  assert.equal(item.alternatives[0].reason, '易联想到经络')
  for (const field of ['entries', 'conflicts', 'blocked', 'status', 'aliases'])
    assert.ok(!(field in values))
  for (const word of ['地理', 'spirit', 'vein'])
    assert.deepEqual(matchingPlans([item], 'pending', word), [item])
  const fixed = planValues(editPlan({ kind: 'term' }))
  assert.equal(fixed.context, '')
  assert.equal(fixed.attribute, '固定译名')
  assert.equal(fixed.rules[0].translation, '')
})

test('open attributes and instructions survive editing without server-owned metadata', () => {
  const rule = {
    ...newRule(0),
    end: 8,
    end_paragraph: 2,
    scene: '面对同门',
    viewpoint: '甲',
    instruction: '用双数称谓',
  }
  const item = {
    id: '1',
    status: 'pending',
    entity: '九爷',
    aliases: ['老九'],
    attribute: '意识构成',
    truth: '双魂',
    rules: [rule],
    established_from: 0,
    revealed_at: 11,
    evidence: [{ chapter: 11, paragraph: 2, quote: '双魂', digest: 'server' }],
  }
  const form = editPlan(item)
  form.rules.push(nextRule(form.rules[0]))
  form.rules[1].instruction = '称两位'
  form.rules[1].end = ''
  form.rules[1].end_paragraph = 8
  assert.equal(item.rules.length, 1)
  const values = planValues(form)
  assert.equal(values.established_from, 0)
  assert.equal(values.attribute, '意识构成')
  assert.deepEqual(values.rules, [rule, { ...newRule(8), start_paragraph: 3, instruction: '称两位' }])
  assert.deepEqual(values.evidence, [{ chapter: 11, paragraph: 2, quote: '双魂' }])
  assert.ok(!('id' in values || 'status' in values))
  assert.deepEqual(matchingPlans([item], 'pending', '老九'), [item])
  assert.deepEqual(matchingPlans([item], 'approved', '老九'), [])
  assert.deepEqual(matchingPlans([item], '', '双数'), [item])
  assert.equal(ruleRange(rule), '简介 至 第 8 章第 2 段')
  assert.equal(ruleRange(nextRule({ ...rule, end_paragraph: null })), '第 9 章起')
})

test('batch selection stays on the chosen pending plans across paging, resizing and refresh', async () => {
  const records = ref(
    Array.from({ length: 43 }, (_, index) => ({
      id: String(index),
      entity: index < 41 ? '夏尔' : '艾薇儿',
      status: index === 0 ? 'approved' : index === 1 ? 'rejected' : 'pending',
      rules: [],
    })),
  )
  const {
    status,
    query,
    offset,
    pageSize,
    open,
    pending,
    selected,
    ids,
    checked,
    togglePage,
    toggleAll,
  } = usePlanSelection(records)
  open.value = true
  status.value = ''
  await nextTick()
  togglePage(true)
  assert.equal(ids.value.length, 18)
  assert.equal(checked.value, 18)
  offset.value = pageSize.value
  togglePage(true)
  assert.equal(ids.value.length, 38)
  offset.value = 0
  togglePage(false)
  assert.equal(ids.value.length, 20)
  toggleAll()
  assert.deepEqual(
    ids.value,
    records.value.slice(2).map((r) => r.id),
  )
  query.value = '夏'
  await nextTick()
  assert.equal(selected.value.size, 0)
  assert.equal(pending.value.length, 39)
  toggleAll()
  assert.equal(ids.value.length, 39)
  toggleAll()
  assert.equal(ids.value.length, 0)
  offset.value = 20
  togglePage(true)
  const chosen = ids.value
  pageSize.value = 10
  await nextTick()
  assert.equal(offset.value, 20)
  assert.equal(checked.value, 10)
  assert.deepEqual(ids.value, chosen)
  pageSize.value = 50
  await nextTick()
  assert.equal(offset.value, 0)
  assert.deepEqual(ids.value, chosen)
  records.value = records.value.map((row) => ({ ...row }))
  await nextTick()
  assert.deepEqual(ids.value, chosen)
  records.value = records.value
    .filter(({ id }) => id !== chosen[0])
    .map((row) => {
      if (row.id === chosen[1]) return { ...row, status: 'approved' }
      if (row.id === chosen[2]) return { ...row, history: [{}] }
      if (row.id === chosen[3]) return { ...row, stale: true }
      if (row.id === chosen[4]) return { ...row, blocked: '有冲突' }
      return row
    })
  await nextTick()
  assert.deepEqual(ids.value, chosen.slice(5))
  for (const change of [() => (status.value = 'pending'), () => (open.value = false)]) {
    togglePage(true)
    assert.ok(ids.value.length)
    change()
    await nextTick()
    assert.equal(ids.value.length, 0)
  }
})

test('review of existing plans binds explicit IDs, model, mode and limits to consent', () => {
  const options = planReviewOptions('term', 'smart', ['a', 'b'], 'rev', 'snapshot', {
    profile_id: 'p',
    model: 'reviewer',
    api_key: 'secret',
  })
  assert.deepEqual(options, {
    kind: 'term',
    mode: 'smart',
    ids: ['a', 'b'],
    plan_version: 'rev',
    profile_version: 'snapshot',
    profile_id: 'p',
    model: 'reviewer',
  })
  const estimate = {
    kind: 'term',
    mode: 'smart',
    model: 'reviewer',
    total: 2,
    skipped: 1,
    calls: 1,
    max_calls: 1,
    version: 'estimate',
  }
  assert.equal(matchesPlanReview(options, estimate), true)
  assert.equal(matchesPlanReview(options, { ...estimate, skipped: 2, calls: 0, max_calls: 0 }), true)
  for (const override of [
    { model: 'other' },
    { kind: 'character' },
    { mode: 'full' },
    { version: '' },
    { total: 3 },
    { skipped: -1 },
    { skipped: 3 },
    { calls: 0 },
    { max_calls: 0 },
  ]) {
    assert.equal(matchesPlanReview(options, { ...estimate, ...override }), false)
  }
  const consent = planReviewConsent('甲', estimate, {
    name: '组',
    recipient: 'example.test',
    protocol: 'codex',
  })
  for (const detail of [
    '甲',
    '术语审定',
    '智能审核 1 条',
    'reviewer',
    'example.test',
    '原文引句',
    '最多 1 次',
    'Codex',
  ])
    assert.ok(consent.includes(detail))
})

test('fully automated review discloses lookup scope, changes, protections and request ceiling', () => {
  for (const kind of ['character', 'term']) {
    const estimate = {
      kind,
      mode: 'full',
      model: 'agent',
      total: 3,
      skipped: 1,
      version: 's',
      calls: 1,
      max_calls: 7,
    }
    const group = { name: '组', recipient: 'example.test' }
    const consent = planReviewConsent('甲', estimate, group)
    for (const detail of [
      '全自动审核 2 条',
      '术语库',
      '任意章节',
      '记忆树',
      '修正规则',
      '忽略',
      '剧透',
      '人工锁',
      '原文校验',
      '最多 7 次',
    ])
      assert.ok(consent.includes(detail))
    const smart = planReviewConsent('甲', { ...estimate, mode: 'smart' }, group)
    assert.doesNotMatch(smart, /任意章节|修正规则|忽略/)
  }
})

test('review history separates revised rules, pending decisions, skips and unfinished plans', () => {
  const run = {
    id: 'old-run',
    mode: 'full',
    total: 18,
    processed: 15,
    remaining: ['p1', 'p2', 'p3'],
    counts: { approve: 1, revise: 2, reject: 3, pending: 4, skipped: 5 },
  }
  assert.equal(planReviewStats(run), '确认 1 条 · 修正后确认 2 条 · 忽略 3 条 · 需人工 4 条 · 跳过 5 条')
  assert.equal(resumableReview(run), true)
  for (const change of [{ mode: 'manual' }, { undone: true }, { remaining: [] }, { processed: 18 }])
    assert.equal(resumableReview({ ...run, ...change }), false)
  const review = planReviewOptions(
    'character',
    run.mode,
    run.remaining,
    'current',
    'new-profile-version',
    { profile_id: 'new', model: 'another' },
    run.id,
  )
  assert.deepEqual(review.ids, ['p1', 'p2', 'p3'])
  assert.equal(review.resume, 'old-run')
  const estimate = {
    kind: 'character',
    mode: 'full',
    resume: run.id,
    total: 3,
    skipped: 0,
    calls: 1,
    max_calls: 7,
    model: 'another',
    version: 'estimated',
  }
  assert.equal(matchesPlanReview(review, estimate), true)
  for (const resume of [undefined, null, 'other'])
    assert.equal(matchesPlanReview(review, { ...estimate, resume }), false)
  assert.match(
    planReviewConsent('甲', estimate, { name: '新组', recipient: 'example.test' }),
    /仅继续本批未处理/,
  )
})
