import { onScopeDispose, reactive, ref, watch } from 'vue'

export function workPath(work, suffix = '') {
  return `/api/works/${encodeURIComponent(work)}${suffix}`
}

export async function request(path, { method = 'GET', body, signal, keepalive = false } = {}) {
  const response = await fetch(path, {
    method,
    signal,
    keepalive,
    cache: 'no-store',
    ...(body !== undefined && {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  })
  if (response.status === 401) {
    location.assign('/login')
    throw new Error('登录已过期')
  }
  const data = await response.json().catch(() => null)
  if (!response.ok || !data || data.ok === false) {
    const error = new Error(data?.error || `请求失败（HTTP ${response.status}）`)
    error.status = response.status
    error.data = data
    throw error
  }
  return data
}

export const post = (path, body = {}) => request(path, { method: 'POST', body })
export const remove = (path, body = {}, options = {}) =>
  request(path, { method: 'DELETE', body, ...options })

// A page owns its reads. Writes finish even when the page has been left.
export function useLoader() {
  const busy = ref(false)
  const error = ref('')
  let controller
  onScopeDispose(() => controller?.abort())
  async function load(fetchData, apply) {
    controller?.abort()
    controller = new AbortController()
    const { signal } = controller
    busy.value = true
    error.value = ''
    try {
      const value = await fetchData(signal)
      if (!signal.aborted) apply(value)
    } catch (e) {
      if (!signal.aborted) error.value = e.message
    } finally {
      if (!signal.aborted) busy.value = false
    }
  }
  return { busy, error, load }
}

export const notices = ref([])
let nextId = 0
export function notify(message, type = 'success') {
  const id = ++nextId
  // Fast successive saves shouldn't cover the manuscript with confirmations.
  notices.value = notices.value.filter(
    (item) => item.type !== 'success' && !(item.type === type && item.message === message),
  )
  notices.value.push({ id, message, type })
  setTimeout(() => dismiss(id), type === 'error' ? 8500 : 4500)
}
export function dismiss(id) {
  notices.value = notices.value.filter((item) => item.id !== id)
}
export function report(error) {
  notify(error.message, 'error')
}

export const workspace = reactive({ works: [], tools: [], health: {}, loading: true, error: '' })
let serial = 0
export async function refreshWorks() {
  const current = ++serial
  workspace.loading = true
  try {
    const data = await request('/api/works')
    if (current === serial) {
      workspace.works = data.works
      workspace.error = ''
    }
  } catch (e) {
    if (current === serial) workspace.error = e.message
  } finally {
    if (current === serial) workspace.loading = false
  }
}

export function usePreference(name, fallback) {
  const key = 'novel.panel.' + name
  let value = fallback
  try {
    const stored = localStorage.getItem(key)
    if (stored !== null) {
      if (typeof fallback === 'boolean') value = stored === '1'
      else if (typeof fallback === 'number') value = Number(stored) || fallback
      else value = stored
    }
  } catch {
    /* storage may be unavailable */
  }
  const setting = ref(value)
  watch(
    setting,
    (v) => {
      try {
        localStorage.setItem(key, typeof v === 'boolean' ? Number(v) : v)
      } catch {
        /* optional */
      }
    },
    { flush: 'sync' },
  )
  return setting
}

export function fileData(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(new Error('读取文件失败，请重新选择'))
    reader.readAsDataURL(file)
  })
}
