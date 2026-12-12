import { reactive, computed, shallowRef } from 'vue'
import { notify, post, refreshWorks, report, request, workPath } from './api'

export const job = reactive({
  current: null,
  visible: false,
  expanded: false,
  log: '',
  reconnecting: false,
  starting: false,
})
export const running = computed(() => job.starting || job.current?.state === 'running')
export const finished = shallowRef(null)
let stream
let serial = 0
let retry

export function hideJob() {
  job.visible = false
  try {
    sessionStorage.setItem('novelkit:dismissedJob', job.current.id)
  } catch {
    /* optional */
  }
}
function wasDismissed(meta) {
  try {
    return meta.state !== 'running' && sessionStorage.getItem('novelkit:dismissedJob') === meta.id
  } catch {
    return false
  }
}
function stopStream() {
  clearTimeout(retry)
  stream?.close()
  stream = null
  job.reconnecting = false
}
function complete(meta) {
  stopStream()
  job.current = meta
  if (!meta) {
    job.visible = false
    return
  }
  if (meta.state === 'failed') job.expanded = true
  if (finished.value?.id === meta.id) return
  finished.value = meta
  refreshWorks()
}

function follow(meta, started = false) {
  stopStream()
  job.current = meta
  job.log = meta.log || ''
  job.visible = !wasDismissed(meta)
  job.expanded = meta.state === 'failed'
  if (meta.state !== 'running') {
    if (started) complete(meta)
    return
  }
  const events = new EventSource(`/api/jobs/${meta.id}/stream`)
  stream = events
  function on(name, receive) {
    events.addEventListener(name, (e) => {
      if (events === stream) receive(JSON.parse(e.data))
    })
  }
  on('init', (data) => {
    job.reconnecting = false
    job.log = data.log
    // Wait for the last log bytes in "end" even if this is a reconnect.
    job.current = { ...data.job, state: 'running' }
  })
  on('append', (data) => {
    job.log = (job.log + data.chunk).slice(-128000)
  })
  on('end', (data) => complete(data.job))
  events.onerror = () => {
    if (events !== stream) return
    stopStream()
    job.reconnecting = true
    retry = setTimeout(restoreJob, 1500)
  }
}
export async function restoreJob() {
  if (job.starting || stream) return
  const version = ++serial
  try {
    const { latest } = await request('/api/jobs')
    if (version !== serial) return
    if (!latest) {
      stopStream()
      if (job.current?.state === 'running')
        notify('服务已重启，无法跟踪上次任务。请核对章节内容。', 'error')
      job.current = null
      job.visible = false
      return
    }
    const known = latest.id === job.current?.id
    if (!known || latest.state === 'running' || job.reconnecting)
      follow(latest, job.reconnecting || !!job.current)
  } catch (e) {
    if (version !== serial) return
    if (job.reconnecting) retry = setTimeout(restoreJob, 4000)
    else report(e)
  }
}
export async function startJob(work, kind, body) {
  if (running.value) return false
  ++serial
  job.starting = true
  try {
    const data = await post(workPath(work, '/' + kind), body)
    follow(data.job, true)
    return true
  } catch (e) {
    if (e.data?.active) follow(e.data.active)
    throw e
  } finally {
    job.starting = false
  }
}
export async function cancelJob() {
  const id = job.current?.id
  if (!id || !window.confirm('确定停止当前任务？已经保存的内容会保留。')) return
  try {
    await post(`/api/jobs/${id}/cancel`)
  } catch (e) {
    report(e)
  }
}
