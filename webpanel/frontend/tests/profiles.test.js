import { test } from 'node:test'
import assert from 'node:assert/strict'
import { modelList, mergeDiscovered } from '../src/profiles.js'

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
