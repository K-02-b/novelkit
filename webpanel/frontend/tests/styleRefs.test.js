import { test } from 'node:test'
import assert from 'node:assert/strict'
import { splitTags, mergePins, chapterLabel, sourceName } from '../src/styleRefs.js'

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
