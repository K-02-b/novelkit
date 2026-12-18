<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { ArrowUpRight, Check, Square } from '@lucide/vue'
import { request, useLoader, workspace } from '../api'
import { bookRoute } from '../book'
import { job, cancelJob } from '../jobs'

const props = defineProps({ item: { type: Object, required: true }, unread: Boolean })
defineEmits(['navigate', 'mark-read'])
const pane = ref(null)
const historicalLog = ref('')
const { busy, error, load } = useLoader()
const latest = computed(() => job.current?.id === props.item.id)
const text = computed(() => (latest.value ? job.log : historicalLog.value).trim())
const link = computed(() => {
  const { work, chapter, kind } = props.item
  if (!work || !workspace.works.some((entry) => entry.name === work)) return null
  if (kind === 'observe')
    return { title: '查看逐章分析', to: { ...bookRoute(work, 'analysis'), query: { analysis: props.item.id } } }
  if (kind === 'plan-character' || kind === 'plan-term')
    return {
      title: '查看翻译规划',
      to: { ...bookRoute(work, 'analysis'), query: { plan: kind.slice(5), task: props.item.id } },
    }
  if (kind === 'plan-review-character' || kind === 'plan-review-term')
    return {
      title: '查看规划审核',
      to: {
        ...bookRoute(work, 'analysis'),
        query: { plan: kind.slice('plan-review-'.length), task: props.item.id, planReview: '1' },
      },
    }
  if (kind === 'story-organize')
    return {
      title: '查看整理记录',
      to: { ...bookRoute(work, 'analysis'), query: { organize: props.item.id } },
    }
  if (kind === 'story-review')
    return {
      title: '查看审核记录',
      to: { ...bookRoute(work, 'analysis'), query: { review: props.item.id } },
    }
  if (['cover-summary', 'cover-image'].includes(kind))
    return { title: '查看总结与封面', to: bookRoute(work, 'cover') }
  if (chapter != null) return { title: '查看任务章节', to: bookRoute(work, 'reader', chapter) }
  return null
})

let follow = true
function trackPosition() {
  const el = pane.value
  follow = el.scrollHeight - el.scrollTop - el.clientHeight < 12
}
function scrollEnd() {
  if (pane.value && follow) pane.value.scrollTop = pane.value.scrollHeight
}
onMounted(() => {
  if (latest.value) scrollEnd()
  else
    load(
      (signal) => request('/api/jobs/' + props.item.id, { signal }),
      (data) => {
        historicalLog.value = data.job.log || ''
      },
    )
})
watch(text, scrollEnd, { flush: 'post' })
</script>
<template>
  <div class="job-details stack tight">
    <p v-if="error" class="warn">{{ error }}</p>
    <p v-else-if="busy" class="quiet">正在加载…</p>
    <pre v-else-if="text" ref="pane" @scroll="trackPosition" tabindex="0" aria-label="任务详情">{{
      text
    }}</pre>
    <small v-if="item.state === 'failed'"
      >可用任务编号 <code>{{ item.id }}</code> 查找服务器日志。</small
    >
    <div class="row wrap between" v-if="link || unread || (latest && item.state === 'running')">
      <RouterLink v-if="link" class="text-link" :to="link.to" @click="$emit('navigate')">
        {{ link.title }}<ArrowUpRight :size="15" />
      </RouterLink>
      <button v-if="unread && item.state !== 'running'" class="small ghost" @click="$emit('mark-read')">
        <Check :size="15" />标为已读
      </button>
      <button v-if="latest && item.state === 'running'" class="danger small" @click="cancelJob">
        <Square :size="13" />停止
      </button>
    </div>
  </div>
</template>
<style scoped>
.job-details {
  padding: 0 12px 12px;
  font-size: 13px;
}
pre {
  border-radius: 9px;
  background: var(--field);
  margin: 0;
  padding: 10px 12px;
  font: inherit;
  line-height: 1.7;
  white-space: pre-wrap;
  max-height: min(25dvh, 170px);
  overflow: auto;
}
.text-link {
  min-height: 32px;
}
</style>
