import { test } from 'node:test'
import assert from 'node:assert/strict'
import { taskGroups, translationTarget } from '../src/taskModels.js'

const groups = taskGroups({
  keys: {},
  profiles: [
    { id: 'one', name: '服务甲', configured: true, protocol: 'agy', model: '', models: [] },
    {
      id: 'two',
      name: '服务乙',
      base_url: 'https://api.example.com/v1',
      protocol: 'openai_chat',
      configured: true,
      model: 'text',
      models: ['paint', 'other'],
      capabilities: { paint: { text_output: false } },
    },
  ],
})

test('translation defaults follow the active service while overrides stay pinned', () => {
  assert.match(translationTarget(groups, 'one', null, 'translate').label, /服务甲 · gemini/)
  assert.equal(translationTarget(groups, 'two', null, 'translate').label, '服务乙 · text')
  const choice = { profile_id: 'two', model: 'other' }
  for (const kind of ['translate', 'retranslate', 'refine']) {
    assert.equal(translationTarget(groups, 'one', choice, kind).label, '服务乙 · other')
    assert.match(translationTarget([], 'one', choice, kind).error, /已移除/)
    for (const model of ['paint', 'removed']) {
      assert.ok(translationTarget(groups, 'one', { ...choice, model }, kind).error)
    }
  }
})
