import { reactive, computed, shallowRef } from 'vue'
import { recentTasks } from './jobNotifications'
import { notify, post, refreshWorks, report, request, workPath } from './api'

export const job = reactive({
  current: null,
  open: false,
  recent: [],
  historyError: '',
  loading: false,
  log: '',
  reconnecting: false,
  starting: false,
})
export const running = computed(() => job.starting || job.current?.state === 'running')
export const finished = shallowRef(null)
let stream
let serial = 0
let retry

function stopStream() {
  clearTimeout(retry)
  stream?.close()
  stream = null
  job.reconnecting = false
}
function complete(meta) {
  stopStream()
  job.current = meta
  if (!meta || finished.value?.id === meta.id) return
  job.recent = recentTasks(meta, job.recent)
  finished.value = meta
  refreshWorks()
}

function follow(meta, started = false) {
  stopStream()
  job.current = meta
  job.log = meta.log || ''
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
  const history = job.open
  const following = !!stream
  if (job.starting || (following && !history)) return
  const version = ++serial
  job.loading = true
  job.historyError = ''
  try {
    const { latest, recent } = await request('/api/jobs?recent=1')
    if (version !== serial) return
    job.recent = recent || []
    // Opening the bell must not restart the live stream or overwrite newer events.
    if (following) return
    if (!latest) {
      stopStream()
      if (job.current?.state === 'running')
        notify('服务已重启，无法跟踪上次任务。请核对章节内容。', 'error')
      job.current = null
      job.recent = []
      return
    }
    const known = latest.id === job.current?.id
    if (!known || latest.state === 'running' || job.reconnecting)
      follow(latest, job.reconnecting || !!job.current)
  } catch (e) {
    if (version !== serial) return
    if (job.reconnecting) retry = setTimeout(restoreJob, 4000)
    if (history) job.historyError = e.message
    else if (!job.reconnecting) report(e)
  } finally {
    if (version === serial) job.loading = false
  }
}
export async function startJob(work, kind, body) {
  if (running.value) return false
  ++serial
  job.loading = false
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
