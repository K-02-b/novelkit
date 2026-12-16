<script setup>
import { computed, ref, watch, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import { Bell, Check, ChevronDown, LoaderCircle, Square, TriangleAlert, X } from '@lucide/vue'
import { usePreference } from '../api'
import { job, restoreJob } from '../jobs'
import JobDetails from './JobDetails.vue'

const route = useRoute()
const panel = ref(null)
const selected = ref('')
const seen = usePreference('lastReadJob', '')
const states = {
  running: { label: '进行中', icon: LoaderCircle },
  done: { label: '已完成', icon: Check },
  failed: { label: '任务失败', icon: TriangleAlert },
  cancelled: { label: '已取消', icon: Square },
}
const marker = computed(() => {
  const latest = job.current
  return latest && (latest.state === 'running' || seen.value !== latest.id) ? latest.state : ''
})
const hint = computed(() => {
  if (job.reconnecting) return '任务通知 · 正在重连'
  if (!marker.value) return '任务通知'
  return '任务通知 · ' + states[marker.value].label + (marker.value === 'running' ? '' : '（未读）')
})
const entries = computed(() =>
  job.current
    ? [job.current, ...job.recent.filter((item) => item.id !== job.current.id)].slice(0, 10)
    : [],
)

watch([() => job.open, () => job.current?.id], ([open, id]) => {
  selected.value = open ? id : ''
})
watch([() => job.open, () => job.current], ([open, latest]) => {
  if (open && latest && latest.state !== 'running') seen.value = latest.id
})
watch(
  () => job.open,
  (open) => {
    if (!open) {
      job.recent = []
      return
    }
    panel.value.showModal()
    restoreJob()
  },
  { flush: 'post' },
)
watch(
  () => job.starting,
  (starting) => {
    if (!starting && job.open) restoreJob()
  },
)
watch(
  () => route.fullPath,
  () => panel.value?.close(),
)
onMounted(() => {
  restoreJob()
  window.addEventListener('focus', restoreJob)
})
onUnmounted(() => window.removeEventListener('focus', restoreJob))
</script>

<template>
  <button
    class="ghost icon task-bell"
    aria-label="任务通知"
    aria-haspopup="dialog"
    :aria-expanded="job.open"
    :aria-description="hint"
    :title="hint"
    @click="job.open = true"
  >
    <Bell :size="19" />
    <span v-if="marker" :class="['marker', marker]" />
  </button>
  <dialog
    v-if="job.open"
    ref="panel"
    class="task-panel"
    aria-labelledby="recent-jobs"
    @close="job.open = false"
    @click.self="panel.close()"
  >
    <div class="panel-inner">
      <div class="row between panel-heading">
        <h2 id="recent-jobs">最近任务</h2>
        <button class="icon ghost" aria-label="关闭任务通知" @click="panel.close()"><X /></button>
      </div>
      <div class="entries">
        <p v-if="job.historyError" class="alert">{{ job.historyError }}</p>
        <p v-else-if="!entries.length" class="empty">
          {{ job.loading || job.starting ? '正在加载…' : '暂无任务' }}
        </p>
        <div v-for="item in entries" :key="item.id" class="job-entry">
          <button
            class="ghost entry-toggle"
            :aria-expanded="selected === item.id"
            @click="selected = selected === item.id ? '' : item.id"
          >
            <span class="entry-text">
              <span class="row tight">
                <span class="row tight state" :class="item.state" role="status">
                  <component
                    :is="states[item.state].icon"
                    :size="15"
                    :class="{ spin: item.state === 'running' }"
                  />
                  {{
                    item.id === job.current?.id && job.reconnecting
                      ? '正在重连'
                      : states[item.state].label
                  }}
                </span>
                <time :datetime="item.started" :title="item.started">{{
                  item.started?.slice(5, 16)
                }}</time>
              </span>
              <span class="entry-label" :class="{ truncate: selected !== item.id }">{{
                item.label
              }}</span>
            </span>
            <ChevronDown :class="{ flip: selected === item.id }" />
          </button>
          <JobDetails v-if="selected === item.id" :item="item" @navigate="panel.close()" />
        </div>
      </div>
    </div>
  </dialog>
</template>

<style scoped>
.task-bell {
  position: relative;
}
.task-bell[aria-expanded='true'] {
  background: var(--active);
  color: var(--accent);
}
.marker {
  position: absolute;
  top: 5px;
  right: 5px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 0 2px var(--bg);
}
.marker.running {
  box-shadow: 0 0 0 3px var(--active);
}
.done,
.running {
  color: var(--accent);
}
.failed {
  color: var(--warn);
}
.task-panel {
  inset: 59px clamp(20px, 3vw, 44px) auto auto;
  margin: 0;
  width: min(400px, calc(100vw - 24px));
  max-width: none;
  max-height: none;
}
.task-panel::backdrop {
  background: #040d111c;
  backdrop-filter: none;
}
.panel-inner {
  display: flex;
  flex-direction: column;
  max-height: min(600px, calc(100dvh - 80px));
}
.panel-heading {
  padding: 10px 12px 10px 18px;
  border-bottom: 1px solid var(--line);
}
.panel-heading h2 {
  font-size: 16px;
}
.entries {
  padding: 6px;
  overflow: auto;
  overscroll-behavior: contain;
}
.job-entry + .job-entry {
  border-top: 1px solid var(--line);
}
.entry-toggle {
  width: 100%;
  text-align: left;
  padding: 12px;
  gap: 12px;
}
.entry-toggle:focus-visible {
  outline-offset: -2px;
}
.entry-text {
  display: grid;
  min-width: 0;
  flex: 1;
  gap: 6px;
}
.state {
  font-size: 13px;
  font-weight: 600;
}
.entry-label {
  color: var(--ink);
  white-space: normal;
  overflow-wrap: anywhere;
  line-height: 1.5;
}
.entry-label.truncate {
  white-space: nowrap;
}
time {
  font-weight: 400;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
@media (max-width: 960px) {
  .task-panel {
    inset: 52px 12px auto auto;
  }
}
</style>
