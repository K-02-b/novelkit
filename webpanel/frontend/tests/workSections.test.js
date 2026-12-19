import { test } from 'node:test'
import assert from 'node:assert/strict'
import { analysisRoute, analysisView, collections, queues } from '../src/workSections.js'
import { matchesStatus } from '../src/reviewFilter.js'

test('each work-level tool and review queue has a distinct, reversible URL', () => {
  const destinations = [
    ['analysis', 'analysis'],
    ['plan', 'character'],
    ['plan', 'term'],
    ...Object.keys(queues).map((name) => ['queue', name]),
    ...Object.keys(collections).map((name) => ['memory', name]),
  ]
  for (const [section, tab] of destinations) {
    const route = analysisRoute('雾港 #1', section, tab)
    assert.deepEqual(route.params, { work: '雾港 #1' })
    assert.deepEqual(analysisView(route.query || {}), [section, tab])
  }
})

test('existing task links land in the correct section', () => {
  for (const [query, destination] of [
    [{ review: 'job' }, ['queue', 'story']],
    [{ plan: 'term', planReview: 'job' }, ['queue', 'term']],
    [{ plan: 'character', task: 'job' }, ['plan', 'character']],
    [{ organize: 'job' }, ['memory', 'organize']],
    [{ analysis: 'job' }, ['analysis', 'analysis']],
    [{ section: 'constructor', plan: 'other' }, ['analysis', 'analysis']],
  ])
    assert.deepEqual(analysisView(query), destination)
})

test('manual follow-up selects only open drafts held for the user by AI', () => {
  const review = { decision: 'pending' }
  const rows = [
    { status: 'pending', review },
    { status: 'pending' },
    { status: 'approved', review },
    { status: 'rejected', review },
  ]
  for (const [status, count] of [
    ['', 4],
    ['pending', 2],
    ['manual', 1],
    ['approved', 1],
    ['rejected', 1],
  ])
    assert.equal(rows.filter((row) => matchesStatus(row, status)).length, count)
  assert.equal(
    rows.find((row) => matchesStatus(row, 'manual')),
    rows[0],
  )
})
