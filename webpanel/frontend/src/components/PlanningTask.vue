<script setup>
import { computed, ref, watch } from 'vue'
import { Calculator, LoaderCircle, Sparkles, Square } from '@lucide/vue'
import { request, workPath } from '../api'
import { cancelJob, job, running, startJob } from '../jobs'
import { useStoryModels } from '../useStoryModels'
import {
  matchesEstimate,
  planningBudget,
  planningConsent,
  planningNames,
  planningOptions,
} from '../planning'
import { reviewModes } from '../storyReview'
import ReviewOptions from './ReviewOptions.vue'
import TaskModel from './TaskModel.vue'

const props = defineProps({ work: String, kind: String, version: String, disabled: Boolean })
const emit = defineEmits(['started'])
const { kind } = props
const title = planningNames[kind]
const term = kind === 'term'
const reviewStage = 'plan-review-' + kind
const models = useStoryModels(props.work, [kind, reviewStage])
const { credentials, groups, busy, error, load, loadProfiles, locked, note, refreshing, refreshModels } =
  models
const task = models[kind]
const targets = ref('')
const force = ref(false)
const mode = ref('manual')
const review = models[reviewStage]
const estimate = ref(null)
const options = computed(() =>
  planningOptions(
    kind,
    task.choice,
    credentials.value?.version,
    targets.value,
    force.value,
    mode.value,
    review.choice,
  ),
)
const reviewing = computed(() => job.current?.kind === reviewStage)
const active = computed(
  () =>
    running.value &&
    (reviewing.value || job.current?.kind === 'plan-' + kind) &&
    job.current.work === props.work,
)
const blocked = computed(() => props.disabled || locked.value)
const invalid = computed(
  () =>
    !credentials.value ||
    !!task.error ||
    (mode.value !== 'manual' && !!review.error) ||
    options.value.targets.length > 100,
)
watch([options, refreshing, running, () => props.version], () => {
  estimate.value = null
})
loadProfiles()

function preview() {
  if (invalid.value || blocked.value) return
  estimate.value = null
  const params = options.value
  const version = props.version
  load(
    (signal) =>
      request(workPath(props.work, '/planning'), {
        method: 'POST',
        body: { ...params, action: 'estimate' },
        signal,
      }),
    ({ estimate: plan }) => {
      if (params !== options.value || version !== props.version || running.value) return
      if (!matchesEstimate(params, plan)) {
        error.value = '未能核对规划与审核的模型、模式或请求上限，请重新估算。'
        return
      }
      estimate.value = plan
    },
  )
}
async function start() {
  const plan = estimate.value
  if (!plan?.calls || blocked.value || invalid.value || !matchesEstimate(options.value, plan)) return
  if (!confirm(planningConsent(props.work, plan, task.group, review.group) + '\n现在开始吗？')) return
  error.value = ''
  try {
    if (
      await startJob(props.work, 'planning', {
        ...options.value,
        action: 'start',
        consent: true,
        version: plan.version,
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
  <div class="stack">
    <p v-if="term" class="tip">
      结合后文释义、记忆与术语库选定英文译名。可按语境和章节分开审定，保留人工锁定的译名。规划页包含后文信息。
    </p>
    <p v-else class="tip">
      结合人物卡、剧情记忆和全书原文，发现本书特有的属性。翻译时只提供当前适用的指令。规划页包含后文信息。
    </p>
    <TaskModel
      v-if="credentials"
      :groups="groups"
      :kind="kind"
      :model-value="task.choice"
      :following="task.following"
      :disabled="blocked"
      :refreshing-id="refreshing"
      @update:model-value="task.select"
      @default="task.select(null)"
      @refresh="refreshModels"
    />
    <div v-if="groups.length" class="stack tight">
      <ReviewOptions
        v-model="mode"
        :kind="reviewStage"
        :groups="groups"
        :review="review"
        :disabled="blocked"
        :refreshing="refreshing"
        @refresh="refreshModels"
      />
      <small v-if="mode === 'manual'">新建议保存为待审核规划，确认后才参与翻译。</small>
      <small v-else>仅审核本次新增的规划。可在「审核中心 → 审核记录」查看理由、继续审核或撤销。</small>
    </div>
    <small v-if="busy" class="row tight"
      ><LoaderCircle class="spin" />{{ credentials ? '正在估算…' : '正在读取配置…' }}</small
    >
    <small v-if="note" role="status">{{ note }}</small>
    <fieldset v-if="groups.length" class="stack tight" :disabled="blocked">
      <label
        >{{ term ? '指定术语' : '指定人物'
        }}<input v-model="targets" placeholder="留空自动查找，多个用顿号分隔"
      /></label>
      <small v-if="options.targets.length > 100" class="warn">一次最多指定 100 个对象。</small>
      <label class="check"><input type="checkbox" v-model="force" />重新分析资料未变的对象</label>
    </fieldset>
    <div v-if="running" role="status" class="info stack tight">
      <div class="row wrap between">
        <span class="row tight"
          ><LoaderCircle class="spin" />{{
            active
              ? '正在' + (reviewing ? '审核已有规划' : title) + '，离开后继续运行'
              : '请等待当前任务完成'
          }}</span
        >
        <button v-if="active" class="small" @click="cancelJob">
          <Square />{{ reviewing ? '停止审核' : '停止' }}
        </button>
      </div>
      <small v-if="active">{{ job.log.trim().split('\n').at(-1) }}</small>
    </div>
    <p v-if="error" class="alert" role="alert">
      {{ error }} <button class="small" :disabled="blocked" @click="loadProfiles">重新载入配置</button>
    </p>
    <div v-if="estimate" class="entry stack">
      <strong>待处理 {{ estimate.total - estimate.skipped }} / {{ estimate.total }} 个对象</strong>
      <small>全书 {{ estimate.chapters }} 章 · 跳过 {{ estimate.skipped }} 个对象</small>
      <p v-if="estimate.targets?.length">
        {{ estimate.targets.join('、')
        }}{{ estimate.total - estimate.skipped > estimate.targets.length ? ' 等' : '' }}
      </p>
      <small class="warn" v-if="estimate.unmatched?.length"
        >原文未找到 {{ estimate.unmatched.join('、') }}</small
      >
      <template v-if="estimate.calls">
        <small>{{ estimate.model }} · 基础规划请求 {{ estimate.calls }} 次</small>
        <small v-if="estimate.review">
          {{ reviewModes[estimate.review.mode] }} · {{ estimate.review.model }} · 最多
          {{ estimate.review.max_calls }} 次审核请求
        </small>
        <small>{{ planningBudget(estimate) }}</small>
        <button class="primary" :disabled="blocked || invalid" @click="start">
          <Sparkles />开始{{ title }}
        </button>
      </template>
      <p v-else class="tip">
        {{
          estimate.total
            ? '已处理所有对象，资料有变动后可重新估算。'
            : term
              ? '请指定原文中出现的中文术语。'
              : '请指定原文中出现的名称，或先运行逐章分析。'
        }}
      </p>
    </div>
    <div class="row wrap tight" v-if="!running && groups.length && !estimate?.calls">
      <button :class="{ primary: !estimate }" :disabled="blocked || invalid" @click="preview">
        <Calculator />{{ estimate ? '重新估算' : '估算用量' }}
      </button>
      <small>本地计算，不调用模型</small>
    </div>
  </div>
</template>
