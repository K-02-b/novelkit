import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  splitTags,
  mergePins,
  chapterLabel,
  sourceName,
  preparePolicy,
  uniqueTags,
  hasTag,
} from '../src/styleRefs.js'

test('classify full-width tags and mixed separators without losing display spelling', () => {
  assert.deepEqual(splitTags('科幻、ＳＦ， sf；科幻；  first    contact,\nFirst Contact;'), [
    '科幻',
    'SF',
    'first contact',
  ])
  assert.deepEqual(splitTags('\n , ，'), [])
})

test('adding selected chapters preserves saved pins, chapter zero and separate works', () => {
  const saved = [
    { book: 'a', num: 0 },
    { book: 'a', num: 2 },
  ]
  const pins = mergePins(saved, [
    { book: 'a', num: 0 },
    { book: 'b', num: 2 },
  ])
  assert.deepEqual(pins, [...saved, { book: 'b', num: 2 }])
  assert.equal(saved.length, 2)
})

test('label original and translated snapshots, including removed pins', () => {
  assert.equal(sourceName('original'), '英文原作')
  assert.equal(sourceName('translation'), '已有译文')
  assert.equal(chapterLabel({ chapters: [{ num: 0, title: '简介' }] }, 0), '简介')
  assert.equal(chapterLabel(undefined, 7), '第 7 章')
})

test('genre matching merges labels and preserves the user’s content-sharing choice', () => {
  const config = {
    enabled: false,
    auto: false,
    mode: 'translation',
    excerpts: false,
    tags: ['Fantasy'],
    pins: [{ book: 'a', num: 0 }],
    version: 'v1',
  }
  const prepared = preparePolicy(config, [], ['ＦＡＮＴＡＳＹ', '悬疑'])
  assert.deepEqual(prepared, { ...config, enabled: true, auto: true, tags: ['Fantasy', '悬疑'] })
  assert.deepEqual(preparePolicy(config, [{ book: 'a', num: 0 }]), { ...config, enabled: true })
  assert.deepEqual(preparePolicy(config), config)
  assert.deepEqual(uniqueTags(['SF', 'sf', 'ＳＦ', 'A   b', 'a b']), ['SF', 'A b'])
  assert.equal(hasTag(['ＳＦ', '悬疑'], 'sf'), true)
  assert.equal(config.enabled, false)
})
