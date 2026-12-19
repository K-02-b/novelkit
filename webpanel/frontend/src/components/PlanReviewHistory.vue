<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { History } from '@lucide/vue'
import { request, useLoader, workPath } from '../api'
import { job, running } from '../jobs'
import { planModes, planDecisions, planReviewStats, resumableReview } from '../planning'
import PlanReview from './PlanReview.vue'

const props = defineProps({
  work: String,
  kind: String,
  book: Object,
  disabled: Boolean,
  focus: Boolean,
})
const emit = defineEmits(['undo', 'started'])
const resuming = defineModel('resuming', { type: Boolean, required: true })
const { busy, error, load } = useLoader()
const blocked = computed(() => props.disabled || busy.value || running.value)
const expanded = ref(props.focus)
const selected = ref('')
const runs = shallowRef({ rows: [], total: 0 })
const current = computed(
  () => runs.value.rows.find((run) => run.id === selected.value) || runs.value.rows[0],
)
const details = shallowRef(null)
const reviewing = computed(
  () =>
    running.value &&
    job.current?.work === props.work &&
    ['plan-review-' + props.kind, 'plan-' + props.kind].includes(job.current?.kind),
)

function read(reasons = false) {
  const page = reasons ? details : runs
  const offset = page.value?.rows.length || 0
  const run = reasons ? current.value.id : null
  load(
    (signal) =>
      request(workPath(props.work, '/planning'), {
        method: 'POST',
        signal,
        body: { action: 'review-history', kind: props.kind, offset, ...(run && { run_id: run }) },
      }),
    (data) => {
      if (run && current.value?.id !== run) return
      page.value = {
        total: data.total,
        rows: [...(page.value?.rows || []), ...(reasons ? data.entries : data.runs)],
      }
    },
  )
}
function started() {
  resuming.value = false
  emit('started')
}
function reload() {
  resuming.value = false
  details.value = null
  selected.value = ''
  runs.value = { rows: [], total: 0 }
  if (expanded.value) read()
}
watch([expanded, () => props.book], reload, { immediate: true })
watch(selected, () => {
  details.value = null
  resuming.value = false
})
// Only refresh visible progress. The parent replaces its book snapshot on completion.
watch([expanded, reviewing, () => job.log], ([show, active], _, cleanup) => {
  if (!show || !active || busy.value || details.value || selected.value) return
  const timer = setTimeout(() => {
    if (!busy.value && !details.value && !selected.value) reload()
  }, 700)
  cleanup(() => clearTimeout(timer))
})
</script>

<template>
  <details class="review-history" :open="expanded" @toggle="expanded = $event.target.open">
    <summary><History :size="15" /> 审核记录</summary>
    <div v-if="expanded" class="stack tight">
      <p v-if="error" class="alert" role="alert">
        {{ error }} <button class="small" :disabled="busy" @click="reload">重新载入审核记录</button>
      </p>
      <small v-if="busy">正在读取审核记录…</small>
      <template v-if="current">
        <select
          aria-label="规划审核批次"
          :value="current.id"
          :disabled="busy || disabled"
          @change="selected = $event.target.value"
        >
          <option v-for="run of runs.rows" :key="run.id" :value="run.id">
            {{ run.at.replace('T', ' ') }} · {{ planModes[run.mode] }} · {{ run.total }} 条{{
              run.undone ? ' · 已撤销' : ''
            }}
          </option>
        </select>
        <button v-if="runs.rows.length < runs.total" class="small" :disabled="busy" @click="read()">
          载入更早批次 · 还有 {{ runs.total - runs.rows.length }} 批
        </button>
        <small v-if="current.model">{{ current.model }}</small>
        <strong
          >已处理 {{ current.processed }} / {{ current.total }} 条 · 未处理
          {{ current.total - current.processed }} 条</strong
        >
        <small>{{ planReviewStats(current) }}</small>
        <div class="row between wrap tight">
          <button
            v-if="current.processed"
            class="inline"
            :disabled="busy"
            :aria-expanded="!!details"
            @click="details ? (details = null) : read(true)"
          >
            {{ details ? '收起' : '查看' }}审核理由
          </button>
          <button
            v-if="resumableReview(current)"
            class="small"
            :disabled="blocked"
            @click="resuming = !resuming"
          >
            {{ resuming ? '取消续跑' : '继续审核' }}
          </button>
          <small v-if="current.undone">已撤销</small>
          <small v-else-if="!current.can_undo && current.processed">{{
            current.processed === current.counts.skipped
              ? '本批没有修改规划。'
              : '部分规划已再次修改，无法整批撤销。'
          }}</small>
          <button
            v-else-if="current.can_undo && !resuming"
            class="small"
            :disabled="blocked"
            @click="emit('undo', current)"
          >
            撤销本批
          </button>
        </div>
        <div v-if="details" class="stack tight">
          <div v-for="item of details.rows" :key="item.id" class="pair stack tight">
            <strong
              >{{ item.entity }} · {{ item.attribute }} · {{ planDecisions[item.decision] }}</strong
            >
            <span>{{ item.reason }}</span>
            <small v-if="item.model">{{ item.model }}</small>
          </div>
          <button
            v-if="details.rows.length < details.total"
            class="small"
            :disabled="busy"
            @click="read(true)"
          >
            更多理由 · 还有 {{ details.total - details.rows.length }} 条
          </button>
        </div>
        <template v-if="resuming && resumableReview(current)">
          <strong
            >继续{{ planModes[current.mode] }} · 仅本批剩余 {{ current.remaining.length }} 条</strong
          >
          <small>保持原审核方式，可另选模型。已审过的条目和留给人工的条目都会跳过。</small>
          <PlanReview
            :key="current.id"
            :work="work"
            :kind="kind"
            :mode="current.mode"
            :resume="current.id"
            :version="book.version"
            :ids="current.remaining"
            :disabled="disabled || busy"
            @started="started"
          />
        </template>
      </template>
      <small v-else-if="!busy && !error">暂无批量审核记录。</small>
    </div>
  </details>
</template>

<style scoped>
.review-history {
  border-bottom: 1px solid var(--line);
  padding-bottom: 10px;
  margin: 0 0 12px;
  overflow-wrap: anywhere;
}
.review-history > summary {
  color: var(--muted);
  font-size: 13px;
}
.review-history select {
  width: 100%;
}
</style>
