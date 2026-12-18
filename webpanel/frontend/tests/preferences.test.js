import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ref } from 'vue'
import { usePreference } from '../src/preferences.js'

function store(t) {
  const values = new Map()
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: { getItem: (key) => values.get(key) ?? null, setItem: (key, v) => values.set(key, v) },
  })
  t.after(() => delete globalThis.localStorage)
  return values
}

test('legacy scalars keep their keys, including false and zero', (t) => {
  const values = store(t)
  values.set('novel.panel.light', '0')
  const light = usePreference('light', true)
  assert.equal(light.value, false)
  light.value = true
  assert.equal(values.get('novel.panel.light'), '1')
  usePreference('position', 1).value = 0
  assert.equal(usePreference('position', 1).value, 0)
})

test('invalid storage and invalid assignments never override a permitted preference', (t) => {
  const values = store(t)
  values.set('novel.panel.light', 'corrupt')
  assert.equal(usePreference('light', true).value, true)
  values.set('novel.panel.mode', 'invalid')
  const mode = usePreference('mode', 'both', { choices: ['both', 'en'] })
  assert.equal(mode.value, 'both')
  mode.value = 'en'
  mode.value = 'unknown'
  mode.value = { text: 'private' }
  assert.equal(mode.value, 'en')
  assert.equal(values.get('novel.panel.mode'), 'en')
  for (const bad of ['', ' ', 'NaN', 'Infinity', '-1', '42']) {
    values.set('novel.panel.size', bad)
    assert.equal(usePreference('size', 17, { validate: (n) => n >= 13 && n <= 26 }).value, 17)
  }
})

test('account and work scopes switch synchronously without leaking a previous choice', (t) => {
  const values = store(t)
  const account = ref(null)
  const work = ref('甲.乙')
  const preferences = () => usePreference('page', 20, { scope: () => [account.value, work.value] })
  const page = preferences()
  page.value = 10
  assert.equal(values.size, 0)
  account.value = '1'
  assert.equal(page.value, 20)
  page.value = 50
  assert.equal(preferences().value, 50)
  account.value = '1.甲'
  work.value = '乙'
  assert.equal(page.value, 20)
  page.value = 10
  account.value = '1'
  work.value = '甲.乙'
  assert.equal(page.value, 50)
  work.value = ''
  assert.equal(page.value, 20)
  page.value = 30
  assert.equal(values.size, 2)
})

test('blocked storage and full storage leave interface controls usable', (t) => {
  store(t)
  globalThis.localStorage.setItem = () => { throw new Error('quota') }
  const first = usePreference('tab', 'a')
  first.value = 'b'
  assert.equal(first.value, 'b')
  Object.defineProperty(globalThis, 'localStorage', { get() { throw new Error('denied') } })
  const second = usePreference('tab', 'a')
  second.value = 'b'
  assert.equal(second.value, 'b')
})