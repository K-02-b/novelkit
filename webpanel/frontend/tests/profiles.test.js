import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  modelList,
  mergeDiscovered,
  refreshNotice,
  inspectEndpoint,
  filterModels,
  highlightParts,
  capabilityRecords,
  capabilitiesChanged,
  capabilitySummary,
  protocolChange,
  connectionFields,
  protocolInfo,
} from '../src/profiles.js'

test('refresh distinguishes capability backfill from new model IDs and from image support', () => {
  const note = refreshNotice({ count: 3, changed: true, added: 0, removed: 0, image_info: 2 })
  assert.match(note, /已更新并保存模型能力/)
  assert.match(note, /2 个模型标明了是否支持识图或生图/)
  assert.doesNotMatch(note, /新增|移除/)
  const ids = refreshNotice({ count: 3, changed: false, image_info: 0 })
  assert.match(ids, /没有变化/)
  assert.match(ids, /服务未提供识图或生图标记/)
})

test('refresh explains partial lists and protected model selections', () => {
  const note = refreshNotice({
    count: 2,
    added: 1,
    missing: 2,
    missing_current: true,
    truncated: true,
    image_info: 0,
  })
  assert.match(note, /新增 1 个/)
  assert.match(note, /未清理旧模型/)
  assert.match(note, /已保留原选择/)
  assert.match(refreshNotice({ count: 1, removed: 2, image_info: 0 }), /移除 2 个/)
})

test('changing to a subscription clears API credentials and previous model IDs', () => {
  const fields = {
    protocol: 'openai_chat',
    base_url: 'https://api.example',
    api_key: 'secret',
    model: 'old',
    models: 'one\ntwo',
  }
  Object.assign(fields, protocolChange(fields.protocol, 'agy'))
  assert.deepEqual(fields, {
    protocol: 'agy',
    base_url: '',
    api_key: '',
    model: 'gemini-4-hydrogen-low',
    models: '',
  })
  assert.equal(protocolInfo('agy').subscription.login, 'agy login')
  fields.model = 'manual'
  Object.assign(fields, protocolChange(fields.protocol, 'openai_responses'))
  assert.equal(fields.model, '')
  assert.deepEqual(connectionFields(fields), { protocol: 'openai_responses', base_url: '', api_key: '' })
  assert.deepEqual(protocolChange('openai_chat', 'dashscope'), { protocol: 'dashscope' })
})

test('subscription probes never include a fallback API address or an old key', () => {
  const form = { protocol: 'agy', base_url: 'https://api.example', api_key: 'secret' }
  assert.deepEqual(connectionFields(form), { protocol: 'agy' })
  const endpoint = inspectEndpoint(form.base_url, form.protocol)
  assert.ok(endpoint.valid)
  assert.equal(endpoint.normalized, '')
  assert.equal(endpoint.chatUrl, '')
  assert.equal(endpoint.modelsUrl, '')
})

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
  assert.equal(
    inspectEndpoint('', 'dashscope').normalized,
    'https://dashscope.aliyuncs.com/compatible-mode/v1',
  )
  assert.equal(inspectEndpoint('', 'openai_responses').normalized, 'https://api.openai.com/v1')
  assert.equal(inspectEndpoint('', 'openai_chat').normalized, 'https://api.deepseek.com')
})

test('profile saves keep only selected model IDs and explicit, typed capabilities', () => {
  const raw = {
    art: {
      image_input: false,
      image_output: true,
      text_input: true,
      text_output: 'false',
      context_length: 128000,
      max_input_tokens: 0,
      max_output_tokens: 1.5,
      description: 'do not persist',
    },
    ART: { image_input: true },
    ['__proto__']: { text_input: false },
  }
  const rows = capabilityRecords(raw, ['art', 'custom', '__proto__', 'constructor'])
  assert.deepEqual(Object.keys(rows), ['art', '__proto__'])
  assert.equal(rows.__proto__.text_input, false)
  assert.deepEqual(rows.art, {
    image_input: false,
    image_output: true,
    text_input: true,
    text_output: null,
    context_length: 128000,
    max_input_tokens: null,
    max_output_tokens: null,
  })
  assert.deepEqual(capabilityRecords(undefined, ['custom']), {})
})

test('refreshing the same IDs can change capabilities without making an unannotated profile dirty', () => {
  const models = ['a', 'b']
  const unknown = capabilityRecords({ a: {}, b: {} }, models)
  assert.equal(capabilitiesChanged(undefined, unknown, models), false)
  const saved = { a: { image_output: false }, b: { max_input_tokens: 8192 } }
  assert.equal(capabilitiesChanged(saved, capabilityRecords(saved, models), models), false)
  assert.equal(capabilitiesChanged(saved, unknown, ['a']), true)
  assert.equal(capabilitiesChanged(saved, { a: { image_output: true } }, ['a']), true)
  assert.equal(capabilitiesChanged(saved, { ...saved, b: { max_input_tokens: 16384 } }, models), true)
  assert.equal(capabilitiesChanged(saved, {}, ['custom']), false)
})

test('model hints distinguish known limits, explicit non-support and missing information', () => {
  const row = {
    image_input: true,
    image_output: false,
    context_length: 128000,
    text_input: true,
    text_output: true,
    max_input_tokens: 121000,
    max_output_tokens: 7000,
  }
  assert.equal(capabilitySummary(row, true), '可识图 · 不支持生图 · 上下文 128K')
  assert.equal(
    capabilitySummary(row),
    '图像输入 支持 · 图像输出 不支持 · 上下文 128,000 token · 文本输入 支持 · 文本输出 支持 · 输入上限 121,000 token · 输出上限 7,000 token',
  )
  assert.equal(capabilitySummary({ image_output: true }), '图像输入 未知 · 图像输出 支持 · 上下文 未知')
  assert.equal(capabilitySummary({ context_length: 32768 }, true), '上下文 32,768')
  assert.equal(capabilitySummary(undefined, true), '')
  assert.match(capabilitySummary({ image_output: null }), /能力未知/)
})

test('switching subscriptions resets the model and never sends an API credential', () => {
  const changed = protocolChange('agy', 'codex')
  assert.equal(changed.model, 'gpt-5.4')
  assert.equal(changed.models, '')
  assert.equal(inspectEndpoint('', 'codex').normalized, '')
  assert.deepEqual(connectionFields({ ...changed, api_key: 'old', base_url: 'https://old.invalid' }), {
    protocol: 'codex',
  })
})
