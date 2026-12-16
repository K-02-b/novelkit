import { test } from 'node:test'
import assert from 'node:assert/strict'
import { coverGroups, initialChoice, inputCount, modelStatus, usageNotice } from '../src/cover.js'

test('a subscription profile uses CLI defaults and resets book image modes saved for an API', () => {
  const group = { id: 'a', protocol: 'agy', model: '', models: ['manual'], configured: true }
  const [subscription] = coverGroups({ profiles: [group] })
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
  const groups = coverGroups({ profiles, keys: { API_MODEL: { default: 'standard' } } })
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
