import { test } from 'node:test'
import assert from 'node:assert/strict'
import { usePreference, transferBookPreferences } from '../src/preferences.js'
import { taskGroups, initialChoice, modelStatus, usageNotice } from '../src/taskModels.js'
import {
  coverModelKey,
  followsCoverDefault,
  inputCount,
  summaryConsent,
  summaryProgress,
} from '../src/cover.js'

test('summary estimates count remaining calls, including merges and final synthesis', () => {
  const plan = { chapters: 598, chars: 1269243, chunks: 149, calls: 166 }
  const fresh = summaryConsent('长篇', plan)
  assert.match(fresh, /全部原文/)
  assert.match(fresh, /预计请求 166 次/)
  assert.match(fresh, /自动保存/)
  assert.match(fresh, /最多自动重试 2 次/)
  assert.match(fresh, /兼容性重试另计/)
  assert.match(fresh, /额外收费/)
  const resumed = summaryConsent('长篇', { ...plan, completed: 32 })
  assert.match(resumed, /已自动保存 32\/166 步/)
  assert.match(resumed, /预计还需请求 134 次/)
  assert.match(resumed, /从第 33 步继续/)
  assert.doesNotMatch(resumed, /全部原文/)
  assert.match(summaryProgress({ ...plan, completed: 165 }), /预计还需请求 1 次/)
  assert.equal(summaryProgress({ calls: 1, completed: 0 }), '预计请求 1 次。')
})

test('a subscription profile uses CLI defaults and resets book image modes saved for an API', () => {
  const group = { id: 'a', protocol: 'agy', model: '', models: ['manual'], configured: true }
  const [subscription] = taskGroups({ profiles: [group] })
  const first = initialChoice([subscription], 'a', {}, 'summary')
  assert.equal(first.model, 'gemini-4-hydrogen-low')
  assert.equal(subscription.recipient, 'agy 订阅（Antigravity CLI）')
  assert.match(usageNotice(subscription), /订阅额度/)
  assert.match(usageNotice({ protocol: 'openai_chat' }), /费用/)
  const saved = { profile_id: 'a', model: 'manual', mode: 'images' }
  const choice = initialChoice([subscription], 'a', saved, 'image')
  assert.deepEqual(choice, { ...saved, mode: 'auto' })
  assert.equal(modelStatus(subscription, choice, 'image').error, undefined)
})

test('the subscription image limit counts an original used as a base once', () => {
  const group = { protocol: 'agy', models: ['manual'] }
  const references = [{ id: 'original' }, { id: 'genre' }, { id: 'another' }]
  const status = (kind, base) =>
    modelStatus(group, { model: 'manual' }, kind, inputCount(references, base))
  assert.equal(status('image', { id: 'original' }).error, undefined)
  assert.match(status('image', { id: 'generated' }).error, /最多 3 张/)
  assert.equal(status('summary', { id: 'generated' }).error, undefined)
  assert.equal(
    modelStatus({ ...group, protocol: 'openai_chat' }, { model: 'manual' }, 'image', 4).error,
    undefined,
  )
})

test('cover choices stay book-local, honor saved models and skip unconfigured profiles', () => {
  const profiles = [
    { id: 'empty', configured: false },
    { id: 'active', configured: true, models: ['other'], model: '' },
    {
      id: 'images',
      configured: true,
      model: 'text',
      models: ['text', 'art'],
      capabilities: { art: { image_output: true } },
    },
  ]
  const groups = taskGroups({ profiles, keys: { API_MODEL: { default: 'standard' } } })
  assert.deepEqual(
    groups.map((g) => g.id),
    ['active', 'images'],
  )
  assert.deepEqual(groups[0].models, ['standard', 'other'])
  assert.equal(initialChoice(groups, 'active', {}, 'summary').model, 'standard')
  assert.deepEqual(initialChoice(groups, 'active', {}, 'image'), {
    profile_id: 'images',
    model: 'art',
    mode: 'auto',
  })
  const saved = { profile_id: 'active', model: 'other', mode: 'chat' }
  assert.deepEqual(initialChoice(groups, 'active', saved, 'image'), saved)
  assert.deepEqual(profiles[1].models, ['other'])
})

test('summary needs input and output while unreported capabilities remain usable', () => {
  const choice = { model: 'text' }
  const group = { models: ['text'] }
  assert.equal(modelStatus(group, choice, 'summary').unknown, true)
  for (const flag of ['text_input', 'text_output']) {
    group.capabilities = { text: { [flag]: false } }
    assert.ok(modelStatus(group, choice, 'summary').error)
  }
  assert.ok(modelStatus(group, { model: 'removed' }, 'image').error)
})

test('Responses can use an image tool, but references still require image input', () => {
  const group = {
    protocol: 'openai_chat',
    models: ['a'],
    capabilities: { a: { image_output: false, image_input: false } },
  }
  const status = (mode, refs = false) => modelStatus(group, { model: 'a', mode }, 'image', refs)
  assert.ok(status('auto').error)
  assert.equal(status('responses').error, undefined)
  assert.ok(status('responses', true).error)
  group.protocol = 'openai_responses'
  assert.equal(status('auto').error, undefined)
  assert.ok(status('images').error)
  group.protocol = 'anthropic_messages'
  assert.ok(status('responses').error)
})

test('Codex uses the native image tool and honors input modalities', () => {
  const group = {
    protocol: 'codex',
    models: ['text', 'vision'],
    capabilities: {
      text: { image_input: false },
      vision: { image_input: true, image_output: false },
    },
  }
  assert.match(usageNotice(group), /Codex 订阅额度/)
  assert.ok(modelStatus(group, { model: 'text' }, 'image', 1).error)
  assert.equal(modelStatus(group, { model: 'vision' }, 'image', 7).error, undefined)
  assert.ok(modelStatus(group, { model: 'vision' }, 'image', 8).error)
})

test('cover defaults track the current model without replacing a saved choice or a new image recommendation', () => {
  const saved = { profile_id: 'art', model: 'draw', mode: 'images' }
  const active = { profile_id: 'active', model: 'text', mode: 'auto' }
  const marker = coverModelKey(saved)
  assert.equal(coverModelKey({ ...saved, api_key: 'hidden' }), marker)
  assert.equal(followsCoverDefault(saved, '', 'image', saved, active), false)
  assert.equal(followsCoverDefault(saved, marker, 'image', saved, active), true)
  for (const change of [{ profile_id: 'other' }, { model: 'other' }, { mode: 'auto' }]) {
    assert.equal(followsCoverDefault({ ...saved, ...change }, marker, 'image', saved, active), false)
  }
  assert.equal(followsCoverDefault(null, '', 'image', saved, active), false)
  assert.equal(followsCoverDefault(null, '', 'image', active, active), true)
  assert.equal(followsCoverDefault(null, '', 'summary', active, active), true)
  assert.equal(followsCoverDefault(active, '', 'summary', active, active), false)
})

test('renaming a book moves only its default markers and retiring it clears them', (t) => {
  const prefs = new Map()
  globalThis.localStorage = {
    getItem: (key) => prefs.get(key) ?? null,
    setItem: (key, value) => prefs.set(key, value),
    removeItem: (key) => prefs.delete(key),
  }
  t.after(() => delete globalThis.localStorage)
  const markers = ['cover.summaryDefault', 'cover.imageDefault']
  for (const key of markers) {
    usePreference(key, '', { scope: '甲' }).value = 'a'
    usePreference(key, '', { scope: '乙' }).value = 'b'
  }
  transferBookPreferences('甲', '丙')
  for (const key of markers) {
    assert.equal(usePreference(key, '', { scope: '甲' }).value, '')
    assert.equal(usePreference(key, '', { scope: '丙' }).value, 'a')
  }
  transferBookPreferences('丙')
  for (const key of markers) {
    assert.equal(usePreference(key, '', { scope: '丙' }).value, '')
    assert.equal(usePreference(key, '', { scope: '乙' }).value, 'b')
  }
})
