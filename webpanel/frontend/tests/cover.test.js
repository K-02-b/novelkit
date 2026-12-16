import { test } from 'node:test'
import assert from 'node:assert/strict'
import { coverGroups, initialChoice, modelStatus } from '../src/cover.js'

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
