import { computed, onScopeDispose, ref, toValue, watch } from 'vue'

function storageKey(name, options) {
  // Preserve the keys and scalar format used by the original reader settings.
  if (!('scope' in options)) return 'novel.panel.' + name
  const scope = toValue(options.scope)
  const parts = Array.isArray(scope) ? scope : [scope]
  if (
    !parts.length ||
    !parts.every((v) => (typeof v === 'string' && v.trim()) || Number.isSafeInteger(v))
  )
    return null
  return 'novel.panel.scoped.' + JSON.stringify([name, ...parts])
}

// Enumerate only book-owned preferences. Account and global keys may contain
// identical names, and must never be moved or cleared with a book.
function bookKeys(work) {
  const keys = ['novel.panel.memory.' + work, 'novel.panel.semantic.' + work]
  const add = (name, ...scope) => keys.push(storageKey(name, { scope }))
  for (const name of [
    'chapters.filter',
    'cover.summaryDefault',
    'cover.imageDefault',
    'glossary.tab',
    'memory.collection',
    'recall.semantic',
    'review.comparison',
    'story.graph',
    'story.planKind',
    'story.treeStatus',
  ])
    add(name, work)
  add('glossary.category', 'work', work)
  for (const type of ['term', 'chapter']) add('recall.scope', work, type)
  for (const view of ['chapter', 'book']) {
    add('story.view', work, view)
    add('story.pageSize', work, view)
  }
  for (const kind of ['character', 'term']) {
    add('planning.status', work, kind)
    add('planning.pageSize', work, kind)
  }
  return keys
}

export function transferBookPreferences(oldName, newName) {
  const destination = newName && bookKeys(newName)
  bookKeys(oldName).forEach((key, index) => {
    try {
      if (destination) {
        const value = localStorage.getItem(key)
        if (value === null) localStorage.removeItem(destination[index])
        else localStorage.setItem(destination[index], value)
      }
      localStorage.removeItem(key)
    } catch {
      // Preserve the original if the copy fails.
    }
  })
}

// Only opt in harmless scalar controls. A missing account/work never falls back
// to a shared key. Pass a getter for scopes that can change without remounting.
export function usePreference(name, fallback, options = {}) {
  const key = computed(() => storageKey(name, options))
  const value = ref(fallback)
  const valid = (v) =>
    typeof v === typeof fallback &&
    (typeof v === 'string' || typeof v === 'boolean' || Number.isFinite(v)) &&
    (!options.choices || options.choices.includes(v)) &&
    (!options.validate || options.validate(v))

  function read(key) {
    if (!key) return fallback
    try {
      const raw = localStorage.getItem(key)
      if (raw === null) return fallback
      let v = raw
      if (typeof fallback === 'boolean') {
        if (raw !== '0' && raw !== '1') return fallback
        v = raw === '1'
      } else if (typeof fallback === 'number') {
        if (!raw.trim()) return fallback
        v = Number(raw)
      }
      return valid(v) ? v : fallback
    } catch {
      return fallback
    }
  }
  watch(key, (next) => (value.value = read(next)), { immediate: true, flush: 'sync' })
  if (options.syncTabs) {
    const sync = (event) => {
      if (event.key == null || event.key === key.value) value.value = read(key.value)
    }
    window.addEventListener('storage', sync)
    onScopeDispose(() => window.removeEventListener('storage', sync))
  }
  return computed({
    get: () => value.value,
    set(v) {
      if (!valid(v)) return
      if (key.value) {
        try {
          localStorage.setItem(key.value, String(typeof v === 'boolean' ? Number(v) : v))
        } catch {
          // Private browsing and quota failures must not disable the control.
        }
      }
      value.value = v
    },
  })
}
