import { test } from 'node:test'
import assert from 'node:assert/strict'
import { defaultChoice, initialChoice, modelStatus, taskGroups } from '../src/taskModels.js'
import { analysisChoice, rememberAnalysis } from '../src/book.js'

const stages = [
  'analysis',
  'review',
  'organize',
  'character',
  'term',
  'plan-review-character',
  'plan-review-term',
]
const profiles = [
  {
    id: 'image',
    configured: true,
    model: 'painter',
    models: ['painter'],
    capabilities: { painter: { image_output: true } },
  },
  {
    id: 'text',
    configured: true,
    model: 'writer',
    models: ['other'],
    capabilities: { writer: { image_output: false } },
  },
  { id: 'subscription', configured: true, protocol: 'agy', model: '', models: ['other'] },
  { id: 'unconfigured', configured: false, models: [] },
]
const groups = (active_id) => taskGroups({ profiles, active_id, keys: {} })

test('default follows the active group and its actual current model without leaking UI state', () => {
  for (const kind of [...stages, 'summary']) {
    assert.deepEqual(defaultChoice(groups('text'), kind), { profile_id: 'text', model: 'writer' })
    assert.deepEqual(defaultChoice(groups('subscription'), kind), {
      profile_id: 'subscription',
      model: 'gemini-4-hydrogen-low',
    })
  }
  for (const active of ['missing', 'unconfigured']) {
    const choice = defaultChoice(groups(active), 'analysis')
    assert.deepEqual(choice, { profile_id: '', model: '' })
    assert.ok(modelStatus(undefined, choice, 'analysis').error)
  }
})

test('an explicit image default respects capabilities even when another model was recommended', () => {
  const catalog = groups('text')
  assert.equal(initialChoice(catalog, 'text', null, 'image').model, 'painter')
  const choice = defaultChoice(catalog, 'image')
  assert.deepEqual(choice, { profile_id: 'text', model: 'writer', mode: 'auto' })
  assert.match(
    modelStatus(
      catalog.find((g) => g.active),
      choice,
      'image',
    ).error,
    /不支持直接生成图片/,
  )
})

test('reset removes only the local override for the current book and stage', (t) => {
  const values = new Map()
  globalThis.localStorage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  }
  t.after(() => delete globalThis.localStorage)
  const pinned = { profile_id: 'text', model: 'writer' }
  for (const work of ['甲', '乙']) for (const kind of stages) rememberAnalysis(work, pinned, kind)
  for (const kind of stages) {
    assert.deepEqual(analysisChoice('甲', kind), pinned)
    rememberAnalysis('甲', null, kind)
    assert.equal(analysisChoice('甲', kind), undefined)
    assert.deepEqual(analysisChoice('乙', kind), pinned)
  }
})
