import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  modelList,
  mergeDiscovered,
  inspectEndpoint,
  filterModels,
  highlightParts,
} from '../src/profiles.js'

test('manual models retain the selected deployment and case-sensitive IDs', () => {
  assert.deepEqual(modelList('draft\r\n  DRAFT \n\n draft\nproof', 'proof'), ['proof', 'draft', 'DRAFT'])
  assert.deepEqual(modelList('', 'custom'), ['custom'])
  assert.deepEqual(modelList('  '), [])
})

test('discovery merges unique model IDs with manual entries without accepting multiline values', () => {
  const ids = ['fast', 'draft', 'draft', '', 'two\nlines', 'x'.repeat(257), { id: 'ignored' }]
  assert.deepEqual(mergeDiscovered('fast\nproof', 'custom', ids), {
    added: 1,
    list: 'custom\nfast\nproof\ndraft',
  })
  assert.equal(mergeDiscovered('proof', 'custom', []).added, 0)
})

test('discovery cannot evict existing models when the group reaches capacity', () => {
  const ids = Array.from({ length: 500 }, (_, i) => 'model-' + i)
  const { list, added } = mergeDiscovered('manual', 'custom', ids)
  assert.equal(added, 498)
  assert.deepEqual(list.split('\n'), ['custom', 'manual', ...ids.slice(0, 498)])
})

test('inspectEndpoint previews endpoints and suggests fixes for DashScope / bare hosts / multi-protocol', () => {
  const bare = inspectEndpoint('dashscope.aliyuncs.com', 'openai_chat')
  assert.equal(bare.valid, false)
  assert.equal(bare.suggestion, 'https://dashscope.aliyuncs.com/compatible-mode/v1')
  assert.equal(bare.suggestedProtocol, 'dashscope')

  const dsNative = inspectEndpoint('https://dashscope.aliyuncs.com/api/v1', 'openai_chat')
  assert.equal(dsNative.valid, true)
  assert.ok(dsNative.warning.includes('compatible-mode/v1'))
  assert.equal(dsNative.suggestion, 'https://dashscope.aliyuncs.com/compatible-mode/v1')

  const dsMode = inspectEndpoint('https://dashscope.aliyuncs.com/api/v1', 'dashscope')
  assert.equal(dsMode.valid, true)
  assert.equal(dsMode.chatUrl, 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions')
  assert.equal(dsMode.modelsUrl, 'https://dashscope.aliyuncs.com/compatible-mode/v1/models')

  const resp = inspectEndpoint('https://api.openai.com/v1', 'openai_responses')
  assert.equal(resp.chatUrl, 'https://api.openai.com/v1/responses')
  assert.equal(resp.modelsUrl, 'https://api.openai.com/v1/models')

  const anth = inspectEndpoint('https://api.anthropic.com', 'anthropic_messages')
  assert.equal(anth.chatUrl, 'https://api.anthropic.com/v1/messages')
  assert.equal(anth.modelsUrl, 'https://api.anthropic.com/v1/models')
})

test('filterModels performs case-insensitive substring matching and preserves full list when not filtering', () => {
  const list = ['qwen-max', 'qwen3-coder-plus', 'deepseek-r1', 'MiniMax-M1']
  assert.deepEqual(filterModels(list, 'qwen-max', { filtering: false }), list)
  assert.deepEqual(filterModels(list, 'QWEN', { filtering: true }), ['qwen-max', 'qwen3-coder-plus'])
  assert.deepEqual(filterModels(list, 'coder', { filtering: true }), ['qwen3-coder-plus'])
  assert.deepEqual(filterModels(list, 'minimax', { filtering: true }), ['MiniMax-M1'])
  assert.deepEqual(filterModels(list, 'nonexistent', { filtering: true }), [])
})

test('highlightParts splits all case-insensitive substring matches safely', () => {
  assert.deepEqual(highlightParts('qwen3-coder-plus', 'CODER'), [
    { text: 'qwen3-', match: false },
    { text: 'coder', match: true },
    { text: '-plus', match: false },
  ])
  assert.deepEqual(highlightParts('deepseek-r1', ''), [{ text: 'deepseek-r1', match: false }])
})

test('blank addresses preview each protocol’s own service', () => {
  assert.equal(inspectEndpoint('', 'anthropic_messages').normalized, 'https://api.anthropic.com/v1')
  assert.equal(inspectEndpoint('', 'dashscope').normalized, 'https://dashscope.aliyuncs.com/compatible-mode/v1')
  assert.equal(inspectEndpoint('', 'openai_responses').normalized, 'https://api.openai.com/v1')
  assert.equal(inspectEndpoint('', 'openai_chat').normalized, 'https://api.deepseek.com')
})
