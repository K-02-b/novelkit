import { test } from 'node:test'
import assert from 'node:assert/strict'
import { initialChoice, modelStatus } from '../src/taskModels.js'
import {
  chapterRange,
  filterTree,
  analysisCost,
  paragraphRow,
  visibleAt,
  versionDraft,
  connections,
  duplicateDrafts,
  expectedRevisions,
  keepSelection,
} from '../src/story.js'

test('refresh preserves only unchanged, valid selections across matching pages', () => {
  const rows = ['same', 'edited', 'stale', 'moved'].map((id) => ({ id, revision: id + '1' }))
  const previous = new Map(rows.map((row) => [row.id, row]))
  const page = [rows[0], { ...rows[1], revision: 'edited2' }, { ...rows[2], stale: true }]
  assert.deepEqual(keepSelection([...previous.keys()], page, previous), ['same'])
  const nextPage = [{ id: 'new', revision: 'new1' }, rows[3]]
  assert.deepEqual(keepSelection([...previous.keys()], [...page, ...nextPage], previous), [
    'same',
    'moved',
  ])
})

test('manual writes bind all selected revisions or the original editor revision', () => {
  const before = { id: 'a', revision: 'before' }
  const byId = new Map([
    ['a', { id: 'a', revision: 'after' }],
    ['b', { id: 'b', revision: 'other' }],
  ])
  assert.deepEqual(expectedRevisions({ action: 'edit', id: 'a' }, byId, before), { a: 'before' })
  for (const action of ['approve', 'reject', 'restore'])
    assert.deepEqual(expectedRevisions({ action, ids: ['a', 'b'] }, byId), { a: 'after', b: 'other' })
  for (const action of ['create', 'settings', 'undo_review'])
    assert.equal(expectedRevisions({ action }, byId, before), undefined)
  assert.equal(expectedRevisions({ action: 'approve', ids: ['a', 'legacy'] }, byId), undefined)
})

test('analysis uses text models and never silently replaces a removed profile', () => {
  const group = {
    id: 'p',
    model: 'text',
    models: ['text', 'art'],
    capabilities: { art: { text_output: false } },
  }
  const choice = initialChoice([group], 'p', null, 'analysis')
  assert.deepEqual(choice, { profile_id: 'p', model: 'text' })
  assert.equal(modelStatus(group, choice, 'analysis').unknown, true)
  assert.match(modelStatus(group, { model: 'art' }, 'analysis').error, /分析需要支持文本/)
  const removed = { profile_id: 'old', model: 'other' }
  assert.deepEqual(initialChoice([group], 'p', removed, 'analysis'), removed)
  assert.match(modelStatus(undefined, removed, 'analysis').error, /移除/)
})

test('analysis preserves chapter zero and validates bounds and supplied prices', () => {
  assert.deepEqual(chapterRange('current', 0), { start: 0, end: 0 })
  assert.deepEqual(chapterRange('range', 10, 0, 3), { start: 0, end: 3 })
  assert.deepEqual(chapterRange('all', 10, 4, 1), {})
  for (const invalid of [-1, 1.1, '', null, 4, NaN])
    assert.equal(chapterRange('range', 10, invalid, 3), null)
  const estimate = { input_tokens: 420000, output_tokens: 10000 }
  assert.equal(analysisCost(estimate, 1, 3), 0.45)
  assert.equal(analysisCost(estimate, 0, 3), 0.03)
  assert.equal(analysisCost(estimate, '', 3), null)
  assert.equal(analysisCost(estimate, 1, -1), null)
})

test('evidence jumps by non-empty paragraphs on the appropriate side of aligned rows', () => {
  const rows = [
    { zh_parts: ['甲', '乙'], en_parts: ['ab'] },
    { zh_parts: [], en_parts: ['c'] },
    { zh_parts: ['丁'], en_parts: ['d', 'e'] },
  ]
  assert.equal(paragraphRow(rows, 2), 1)
  assert.equal(paragraphRow(rows, 2, 'en'), 2)
  assert.equal(paragraphRow(rows, 3), 3)
  assert.equal(paragraphRow(rows, 4, 'en'), 3)
  assert.equal(paragraphRow(rows, 4), null)
  assert.equal(paragraphRow(rows, 0), null)
})

const first = {
  id: 'one',
  status: 'approved',
  kind: 'identity',
  subject: '九爷',
  object: '',
  value: '船主的女儿',
  revealed: 1,
  known_by: [],
}
const next = { ...first, id: 'two', value: '新任船长', revealed: 90, known_from: 110 }
test('timeline reflects reader reveal, character knowledge, and inclusive end chapters', () => {
  const data = [next, first]
  assert.deepEqual(visibleAt(data, 0, ''), [])
  assert.deepEqual(visibleAt(data, 89, ''), [first])
  assert.deepEqual(visibleAt(data, 90, ''), [next])
  assert.deepEqual(visibleAt(data, 109, '小舟'), [first])
  assert.deepEqual(visibleAt(data, 110, '小舟'), [next])
  const secret = { ...next, known_by: ['小舟'], until: 130 }
  assert.deepEqual(visibleAt([first, secret], 130, ''), [first])
  assert.deepEqual(visibleAt([first, secret], 130, '小舟'), [secret])
  assert.deepEqual(visibleAt([first, secret], 131, '小舟'), [])
  assert.deepEqual(visibleAt([first, secret], 130, '阿九'), [first])
})

test('a stale successor or contradictory versions suppress the state without reviving older versions', () => {
  const duplicate = { ...next, id: 'three', value: ' 新任船长。' }
  assert.deepEqual(visibleAt([first, { ...next, stale: true }], 100, ''), [])
  assert.deepEqual(visibleAt([first, { ...next, status: 'pending' }], 100, ''), [first])
  assert.deepEqual(visibleAt([first, next, { ...duplicate, value: '舵手' }], 100, ''), [])
  assert.deepEqual(visibleAt([first, next, duplicate], 100, ''), [duplicate])
})

test('historical events coexist and a relationship can be explored from either end', () => {
  const event1 = { ...first, kind: 'event' }
  const event2 = { ...next, kind: 'event' }
  const link = { ...first, kind: 'relationship', object: '小舟', value: '小舟的姐姐' }
  const alias = { ...first, kind: 'alias', object: '阿九' }
  const data = [event1, event2, link, alias]
  assert.deepEqual(new Set(visibleAt(data, 100, '')), new Set(data))
  const graph = connections(data)
  assert.equal(graph.get('九爷').length, 2)
  assert.deepEqual(graph.get('小舟'), [{ item: link, outgoing: false, neighbor: '九爷' }])
  assert.deepEqual(graph.get('阿九'), [{ item: alias, outgoing: false, neighbor: '九爷' }])
})

test('duplicate cleanup only offers other pending exact matches with the same scope', () => {
  const draft = { ...first, id: 'duplicate', status: 'pending' }
  const items = [
    first,
    draft,
    next,
    { ...draft, id: 'changed', stale: true },
    { ...draft, id: 'late', known_from: 100 },
    { ...draft, id: 'short', until: 3 },
    { ...draft, id: 'private', known_by: ['九爷'] },
  ]
  assert.deepEqual(duplicateDrafts(items, first), ['duplicate'])
  assert.deepEqual(duplicateDrafts(items, draft), [])
})

test('memory tree filters facts and cross-links without changing the original nodes', () => {
  const relationship = {
    ...first,
    id: 'link',
    subject: '九爷',
    object: '小舟',
    kind: 'relationship',
    value: '亲属',
    status: 'pending',
    quote: '九爷是小舟的姐姐。',
  }
  const byId = new Map([first, next, relationship].map((item) => [item.id, item]))
  const link = { kind: 'relationship', nodes: [{ id: 'a', title: '亲属', ids: ['link'] }] }
  const tree = [
    {
      name: '九爷',
      count: 3,
      pending: 1,
      branches: [link, { kind: 'identity', nodes: [{ id: 'b', title: '身份', ids: ['one', 'two'] }] }],
    },
    { name: '小舟', count: 1, pending: 1, branches: [link] },
  ]
  assert.equal(filterTree(tree, byId, ' ', ''), tree)
  assert.equal(filterTree(tree, byId, '姐姐', 'pending').length, 2)
  assert.equal(filterTree(tree, byId, '关系', 'approved').length, 0)
  const [entry] = filterTree(tree, byId, '船长', 'approved')
  assert.deepEqual(entry.branches[0].nodes[0].ids, ['two'])
  assert.equal(entry.pending, 0)
  assert.equal(entry.count, 1)
  assert.equal(tree[0].branches[1].nodes[0].ids.length, 2)
})

test('versions retain their own topic, scoped changes, and chapter history', () => {
  const base = { ...first, node_id: 'name', chapter: 1 }
  const update = { ...next, node_id: 'name', operation: 'update', target_id: base.id }
  const extra = {
    ...update,
    operation: 'append',
    target_id: update.id,
    id: 'three',
    value: '新任船长，指挥渔船',
  }
  const event = { ...base, id: 'event', node_id: 'storm', kind: 'event', value: '遇到风暴' }
  const merged = { ...extra, id: 'another', operation: 'merge', target_id: extra.id, revealed: 120 }
  const closed = {
    ...extra,
    id: 'archive',
    operation: 'archive',
    target_id: extra.id,
    known_by: ['小舟'],
    revealed: 125,
  }
  const data = [base, event, update, extra, merged, closed]
  assert.deepEqual(visibleAt(data, 80, ''), [base, event])
  assert.deepEqual(visibleAt(data, 90, '小舟'), [base, event])
  assert.deepEqual(visibleAt(data, 110, '小舟'), [extra, event])
  assert.deepEqual(visibleAt(data, 124, '小舟'), [extra, event])
  assert.deepEqual(visibleAt(data, 125, '小舟'), [event])
  assert.deepEqual(visibleAt(data, 125, ''), [extra, event])
  assert.deepEqual(visibleAt(data, 125, '阿九'), [extra, event])
})

test('new version starts with a new citation and respects the predecessor reveal', () => {
  const source = {
    ...first,
    chapter: 0,
    paragraph: 6,
    quote: '旧依据',
    revealed: 4,
    known_from: 6,
    topic: '职位',
  }
  const draft = versionDraft(source, 0)
  assert.equal(draft.chapter, 4)
  assert.equal(draft.parent, source)
  assert.equal(draft.known_from, 6)
  assert.equal(draft.topic, '职位')
  assert.equal(versionDraft(source, 9).known_from, 9)
  assert.equal(draft.id, undefined)
  assert.equal(draft.quote, undefined)
  assert.equal(draft.value, undefined)
})
