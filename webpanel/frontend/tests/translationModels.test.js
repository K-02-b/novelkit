import { test } from 'node:test'
import assert from 'node:assert/strict'
import { analysisChoice, forgetLocalBook, rememberAnalysis, renameLocalBook } from '../src/book.js'
import { usePreference } from '../src/preferences.js'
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

test('rename, trash and reuse keep model overrides and disabled memory isolated', (t) => {
  const values = new Map()
  globalThis.localStorage = {
    getItem: (k) => values.get(k) ?? null,
    setItem: (k, v) => values.set(k, v),
    removeItem: (k) => values.delete(k),
  }
  t.after(() => delete globalThis.localStorage)
  const choice = { profile_id: 'service', model: 'original' }
  rememberAnalysis('书', { ...choice, api_key: 'never-store' }, 'translate')
  rememberAnalysis('书', { ...choice, model: 'revised' }, 'refine')
  rememberAnalysis('书.2', choice, 'retranslate')
  rememberAnalysis('书.20', choice, 'translate')
  usePreference('memory.书', true).value = false
  usePreference('semantic.书', false).value = true
  const filter = (work) => usePreference('chapters.filter', 'all', { scope: work })
  const size = (work, kind) => usePreference('planning.pageSize', 20, { scope: [work, kind] })
  const category = (scope) => usePreference('glossary.category', '', { scope })
  filter('书').value = 'pending'
  size('书', 'term').value = 50
  size('书.2', 'character').value = 10
  category(['work', '书']).value = 'place'
  category(['global']).value = 'name'
  renameLocalBook('书', '书.2')
  assert.equal(filter('书.2').value, 'pending')
  assert.equal(filter('书').value, 'all')
  assert.equal(size('书.2', 'term').value, 50)
  assert.equal(size('书.2', 'character').value, 20)
  assert.equal(category(['work', '书.2']).value, 'place')
  assert.equal(
    [...values.values()].some((v) => v.includes('never-store')),
    false,
  )
  assert.equal(analysisChoice('书', 'translate'), undefined)
  assert.deepEqual(analysisChoice('书.2', 'translate'), choice)
  assert.equal(analysisChoice('书.2', 'refine').model, 'revised')
  assert.equal(analysisChoice('书.2', 'retranslate'), undefined)
  assert.equal(usePreference('memory.书.2', true).value, false)
  assert.equal(usePreference('semantic.书.2', false).value, true)
  assert.equal(usePreference('memory.书', true).value, true)
  forgetLocalBook('书.2')
  assert.equal(filter('书.2').value, 'all')
  assert.equal(size('书.2', 'term').value, 20)
  assert.equal(category(['global']).value, 'name')
  assert.equal(analysisChoice('书.2', 'translate'), undefined)
  assert.equal(analysisChoice('书.2', 'refine'), undefined)
  assert.equal(usePreference('memory.书.2', true).value, true)
  assert.equal(usePreference('semantic.书.2', false).value, false)
  assert.deepEqual(analysisChoice('书.20', 'translate'), choice)
})
