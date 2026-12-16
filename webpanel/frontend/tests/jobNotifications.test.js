import test from 'node:test'
import assert from 'node:assert/strict'
import { markResultsRead, readTaskIds, recentTasks } from '../src/jobNotifications.js'

const done = (id) => ({ id, state: 'done' })

test('live state wins over the history snapshot and the panel holds ten tasks', () => {
  const running = { id: 'new', state: 'running' }
  const recent = [running, ...Array.from({ length: 10 }, (_, n) => done(String(n)))]
  const items = recentTasks(done('new'), recent)
  assert.equal(items.length, 10)
  assert.deepEqual(items[0], done('new'))
  assert.equal(items[1].id, '0')
  assert.deepEqual(recentTasks(null, recent), [])
})

test('the previous last-read marker preserves older results when upgrading', () => {
  const items = [done('new'), done('last'), done('older')]
  const read = readTaskIds('', 'last', items)
  assert.deepEqual([...read], ['last', 'older'])
  assert.equal(readTaskIds('', 'expired', items).size, 0)
  const saved = markResultsRead(read, [items[0]])
  assert.deepEqual([...readTaskIds(saved, '', items)], ['last', 'older', 'new'])
})

test('bulk and individual reads preserve earlier decisions and skip running jobs', () => {
  const running = { id: 'run', state: 'running' }
  const failed = { id: 'fail', state: 'failed' }
  const cancelled = { id: 'stop', state: 'cancelled' }
  const saved = markResultsRead(new Set(['old']), [cancelled])
  const read = readTaskIds(saved, '', [])
  assert.equal(read.has('fail'), false)
  const all = markResultsRead(read, [running, failed, cancelled])
  assert.deepEqual([...readTaskIds(all, '', [])], ['old', 'stop', 'fail'])
  assert.equal(readTaskIds(all, '', [done('run')]).has('run'), false)
})

test('read history is bounded and contains only job IDs', () => {
  const entries = Array.from({ length: 50 }, (_, i) => ({ ...done(String(i)), label: 'private' }))
  const saved = markResultsRead(new Set(), entries)
  assert.ok(!saved.includes('private'))
  assert.equal(readTaskIds(saved, '', entries).size, 40)
  assert.ok(readTaskIds(saved, '', entries).has('49'))
})
