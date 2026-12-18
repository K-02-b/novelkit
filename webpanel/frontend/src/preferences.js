import { computed, ref, toValue, watch } from 'vue'

function storageKey(name, options) {
  // Preserve the keys and scalar format used by the original reader settings.
  if (!('scope' in options)) return 'novel.panel.' + name
  const scope = toValue(options.scope)
  const parts = Array.isArray(scope) ? scope : [scope]
  if (!parts.length || !parts.every((v) => (typeof v === 'string' && v.trim()) || Number.isSafeInteger(v)))
    return null
  return 'novel.panel.scoped.' + JSON.stringify([name, ...parts])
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