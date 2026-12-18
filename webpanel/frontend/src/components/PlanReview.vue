<script setup>
import { computed, ref, watch } from 'vue'
import { Calculator, LoaderCircle, Sparkles } from '@lucide/vue'
import { request, workPath } from '../api'
import { running, startJob } from '../jobs'
import { matchesPlanReview, planReviewConsent, planReviewOptions } from '../planning'
import { useStoryModels } from '../useStoryModels'
import TaskModel from './TaskModel.vue'

const props = defineProps({
  work: String,
  kind: String,
  mode: String,
  ids: Array,
  version: String,
  resume: String,
  disabled: Boolean,
})
const emit = defineEmits(['started'])
const stage = 'plan-review-' + props.kind
const {
  [stage]: review,
  credentials,
  groups,
  busy,
  error,
  note,
  locked,
  load,
  loadProfiles,
  refreshing,
  refreshModels,
} = useStoryModels(props.work, [stage])
const blocked = computed(() => props.disabled || locked.value)
const estimate = ref(null)
const options = computed(() =>
  planReviewOptions(
    props.kind,
    props.mode,
    props.ids,
    props.version,
    credentials.value?.version,
    review.choice,
    props.resume,
  ),
)
watch([options, running, refreshing], () => {
  estimate.value = null
})
loadProfiles()

function preview() {
  if (blocked.value || review.error || !props.ids.length) return
  estimate.value = null
  const params = options.value
  load(
    (signal) =>
      request(workPath(props.work, '/planning'), {
        method: 'POST',
        body: { ...params, action: 'review-estimate' },
        signal,
      }),
    ({ estimate: plan }) => {
      if (options.value !== params || running.value) return
      if (!matchesPlanReview(params, plan)) {
        error.value = '未能核对审核范围、模型和调用上限，请重新估算。'
        return
      }
      estimate.value = plan
    },
  )
}

async function start() {
  const plan = estimate.value
  if (!plan?.calls || blocked.value || review.error || !matchesPlanReview(options.value, plan)) return
  if (!confirm(planReviewConsent(props.work, plan, review.group) + '\n现在开始吗？')) return
  error.value = ''
  try {
    if (
      await startJob(props.work, 'planning', {
        ...options.value,
        action: 'review-start',
        version: plan.version,
        consent: true,
      })
    )
      emit('started')
  } catch (e) {
    error.value = e.message
    estimate.value = null
  }
}
</script>

<template>
  <div class="stack tight">
    <small v-if="mode === 'full'" class="warn"
      >AI
      可查阅前后章节、记忆树和术语库，判断是否提前泄露剧情，自动确认、修正规则或忽略。保留人工锁和原文校验。误判风险较高。</small
    >
    <small v-else>直接审核已有规划和引文。自动确认依据充分的建议，疑难项保留待审。</small>
    <TaskModel
      v-if="credentials"
      :kind="stage"
      :groups="groups"
      :model-value="review.choice"
      :disabled="blocked"
      :refreshing-id="refreshing"
      @update:model-value="review.select"
      @refresh="refreshModels"
    />
    <small v-if="busy"
      ><LoaderCircle class="spin" /> {{ credentials ? '正在估算…' : '正在读取配置…' }}</small
    >
    <small v-if="note" role="status">{{ note }}</small>
    <p v-if="error" class="alert" role="alert">
      {{ error }} <button class="small" :disabled="blocked" @click="loadProfiles">重新载入配置</button>
    </p>
    <div v-if="estimate" class="stack tight">
      <strong>待审 {{ estimate.total - estimate.skipped }} 条 · 预计 {{ estimate.calls }} 次请求</strong>
      <small v-if="estimate.calls"
        >最多 {{ estimate.max_calls }} 次请求，实际用量以服务商账单为准。</small
      >
      <details v-if="estimate.skipped">
        <summary>跳过 {{ estimate.skipped }} 条 · 查看原因</summary>
        <div class="stack tight">
          <small v-for="item of estimate.skip_reasons" :key="item.reason"
            >{{ item.count }} 条 · {{ item.reason }}</small
          >
        </div>
      </details>
    </div>
    <template v-if="!running && groups.length">
      <button
        v-if="estimate?.calls"
        class="primary"
        :disabled="blocked || !!review.error"
        @click="start"
      >
        <Sparkles />开始审核 {{ estimate.total - estimate.skipped }} 条
      </button>
      <div class="row wrap tight" v-else>
        <button :disabled="blocked || !!review.error" @click="preview">
          <Calculator />估算审核用量
        </button>
        <small>本地计算，不调用模型</small>
      </div>
    </template>
  </div>
</template>
