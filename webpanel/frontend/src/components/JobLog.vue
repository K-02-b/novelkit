<script setup>
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { Check, ChevronDown, LoaderCircle, Square, X, TriangleAlert } from '@lucide/vue'
import { job, restoreJob, cancelJob, hideJob } from '../jobs'
import { bookRoute } from '../book'
const pane = ref(null)
const labels = { running: '进行中', done: '已完成', failed: '任务失败', cancelled: '已取消' }
watch(
  () => [job.log, job.expanded],
  () => {
    if (pane.value) pane.value.scrollTop = pane.value.scrollHeight
  },
  { flush: 'post' },
)
onMounted(() => {
  restoreJob()
  window.addEventListener('focus', restoreJob)
})
onUnmounted(() => window.removeEventListener('focus', restoreJob))
</script>
<template>
  <aside v-if="job.current && job.visible" class="joblog card" aria-label="任务日志">
    <div class="row tight">
      <button
        class="ghost flex truncate"
        :class="{ warn: job.current.state === 'failed' }"
        :aria-expanded="job.expanded"
        @click="job.expanded = !job.expanded"
      >
        <LoaderCircle v-if="job.current.state === 'running'" class="spin" />
        <TriangleAlert v-else-if="job.current.state === 'failed'" />
        <Check v-else-if="job.current.state === 'done'" />
        <Square v-else />
        <strong role="status">{{ job.reconnecting ? '正在重连' : labels[job.current.state] }}</strong>
        <span class="truncate">{{ job.current.label }}</span><ChevronDown
          :class="{ flip: job.expanded }"
        />
      </button>
      <button v-if="job.current.state === 'running'" class="danger small" @click="cancelJob">
        停止
      </button>
      <button v-else class="icon ghost" aria-label="关闭任务日志" @click="hideJob"><X /></button>
    </div>
    <template v-if="job.expanded">
      <RouterLink
        v-if="job.current.work && ['cover-summary', 'cover-image'].includes(job.current.kind)"
        class="text-link"
        :to="bookRoute(job.current.work, 'cover')"
        >查看总结与封面</RouterLink
      >
      <RouterLink
        v-else-if="job.current.work && job.current.chapter != null"
        class="text-link"
        :to="bookRoute(job.current.work, 'reader', job.current.chapter)"
        >查看任务章节</RouterLink
      >
      <pre ref="pane" tabindex="0">{{ job.log }}</pre>
    </template>
  </aside>
</template>
