<script setup>
import { computed, ref, watch } from 'vue'
import { Calculator, LoaderCircle, Sparkles, Square } from '@lucide/vue'
import { request, workPath } from '../api'
import { chapterTitle } from '../book'
import { cancelJob, job, running, startJob } from '../jobs'
import { analysisCost, chapterRange } from '../story'
import {
  analysisConsent,
  hasAnalysisWork,
  matchesRecheck,
  matchesReview,
  reviewOptions,
  reviewBudget,
  reviewModes,
  validRecheckBudget,
} from '../storyReview'
import { useStoryModels } from '../useStoryModels'
import ReviewOptions from './ReviewOptions.vue'
import TaskModel from './TaskModel.vue'

const props = defineProps({ work: String, chapter: Number })
const emit = defineEmits(['started'])
const scope = ref('all')
const start = ref(props.chapter ?? 1)
const end = ref(props.chapter ?? 1)
const force = ref(false)
const recheck = ref(false)
const budget = ref(5)
const estimate = ref(null)
const inputPrice = ref('')
const outputPrice = ref('')
const mode = ref('manual')
const {
  analysis,
  review,
  credentials,
  groups,
  locked,
  busy,
  error,
  note,
  load,
  refreshing,
  loadProfiles,
  refreshModels,
} = useStoryModels(props.work)
const invalidBudget = computed(() => recheck.value && !validRecheckBudget(budget.value))
const invalid = computed(
  () => analysis.error || (mode.value !== 'manual' && review.error) || invalidBudget.value,
)
const affected = computed(() => estimate.value?.recheck)
const startLabel = computed(() => {
  const plan = estimate.value
  if (plan?.calls) return '开始分析 ' + plan.chapters + ' 章'
  if (plan?.resume_drafts) return '继续审核 ' + plan.resume_drafts + ' 条'
  return '开始增量复核'
})
const cost = computed(() => analysisCost(estimate.value, inputPrice.value, outputPrice.value))
const range = computed(() => chapterRange(scope.value, props.chapter, start.value, end.value))
const analyzing = computed(
  () => running.value && job.current?.work === props.work && job.current?.kind === 'observe',
)
watch(
  [
    range,
    force,
    recheck,
    budget,
    () => analysis.choice,
    mode,
    () => review.choice,
    credentials,
    refreshing,
    running,
  ],
  () => {
    estimate.value = null
  },
)
loadProfiles()
function options() {
  return {
    ...range.value,
    force: force.value,
    ...(groups.value.length && {
      ...analysis.choice,
      profile_version: credentials.value.version,
      ...reviewOptions(mode.value, review.choice),
      ...(recheck.value && { recheck_budget: budget.value }),
    }),
  }
}
function preview() {
  if (!range.value || locked.value || !credentials.value || (groups.value.length && invalid.value))
    return
  estimate.value = null
  const body = { ...options(), action: 'estimate' }
  load(
    (signal) => request(workPath(props.work, '/observer'), { method: 'POST', body, signal }),
    (data) => {
      const plan = data.estimate
      if (!matchesRecheck(body.recheck_budget ?? 0, analysis.choice, plan.recheck)) {
        error.value = '未能核对增量复核模型和请求上限，请重新估算。'
        return
      }
      if (
        (plan.resume_drafts && !plan.review) ||
        (hasAnalysisWork(plan) && !matchesReview(mode.value, review.choice, plan.review))
      ) {
        error.value = '未能核对审核模型和调用上限，请重新估算。'
        return
      }
      estimate.value = plan
    },
  )
}
async function analyze() {
  const plan = estimate.value
  if (!hasAnalysisWork(plan) || !range.value || locked.value || invalid.value) return
  const notice = analysisConsent(props.work, plan, analysis.group, review.group)
  if (!confirm(`${notice}\n现在开始吗？`)) return
  error.value = ''
  try {
    if (
      await startJob(props.work, 'observer', {
        ...options(),
        action: 'start',
        consent: true,
        version: plan.version,
      })
    ) {
      estimate.value = null
      emit('started')
    }
  } catch (e) {
    error.value = e.message
    estimate.value = null
  }
}
</script>

<template>
  <div class="stack">
    <div class="stack tight">
      <strong>从中文原文提取剧情记忆</strong>
      <p class="tip">
        逐章提取人物、关系和事件。默认跳过已分析且未修改的章节，中断后可继续。草稿经审核后才用于翻译。
      </p>
    </div>
    <div v-if="credentials" class="stack tight">
      <TaskModel
        kind="analysis"
        :model-value="analysis.choice"
        :following="analysis.following"
        :groups="groups"
        :disabled="locked"
        :refreshing-id="refreshing"
        @refresh="refreshModels"
        @update:model-value="analysis.select"
        @default="analysis.select(null)"
      />
      <small v-if="analysis.group">仅用于本书，不影响翻译和封面模型。</small>
      <ReviewOptions
        v-if="groups.length"
        v-model="mode"
        :review="review"
        :groups="groups"
        :disabled="locked"
        :refreshing="refreshing"
        @refresh="refreshModels"
      />
      <small v-if="note" role="status">{{ note }}</small>
    </div>
    <span v-else-if="busy" class="muted">正在读取分析配置…</span>
    <form @submit.prevent="preview">
      <fieldset class="stack tight" :disabled="locked || !credentials">
        <label class="row tight"
          >分析范围
          <select class="flex" aria-label="分析范围" v-model="scope">
            <option value="all">全书</option>
            <option v-if="chapter != null" value="current">本章</option>
            <option value="range">指定范围</option>
          </select>
        </label>
        <div v-if="scope === 'range'" class="bounds">
          <label
            >起始章<input v-model.number="start" type="number" min="0" max="999999999" required
          /></label>
          <label
            >结束章<input v-model.number="end" type="number" min="0" max="999999999" required
          /></label>
        </div>
        <p v-if="!range" class="warn">请填写有效的章号，结束章不能早于起始章。</p>
        <label class="check"><input v-model="force" type="checkbox" />重新分析未改动的章节</label>
        <template v-if="groups.length">
          <label class="check"><input v-model="recheck" type="checkbox" />复核受影响章节</label>
          <template v-if="recheck">
            <label class="row tight"
              >复核请求上限
              <input
                class="flex"
                v-model.number="budget"
                type="number"
                min="1"
                max="100"
                required
                aria-label="复核请求上限"
              />
              次
            </label>
            <small v-if="invalidBudget" class="warn">请填写 1 到 100 之间的整数。</small>
            <small
              >分析模型将在任务最后复核受前文记忆变动影响的章节。新建议只保存为待审草稿，保留原有记忆和译文。到达上限后，下次可继续。</small
            >
          </template>
        </template>
        <div class="row wrap tight" v-if="!hasAnalysisWork(estimate)">
          <button
            type="submit"
            :class="{ primary: !estimate }"
            :disabled="!range || !!(groups.length && invalid)"
          >
            <LoaderCircle v-if="busy" class="spin" /><Calculator v-else />{{
              estimate ? '重新估算' : '估算用量'
            }}
          </button>
          <small>本地计算，不调用模型</small>
        </div>
      </fieldset>
    </form>
    <div v-if="running" class="info stack tight" role="status">
      <div class="row wrap between">
        <span class="row tight"
          ><LoaderCircle class="spin" />{{
            analyzing ? '正在分析本书，离开后会继续运行' : '请等当前任务完成再分析'
          }}</span
        >
        <button v-if="analyzing" class="small" @click="cancelJob"><Square />停止分析</button>
      </div>
      <small v-if="analyzing">{{ job.log.trim().split('\n').at(-1) }}</small>
    </div>
    <p v-if="error" class="alert" role="alert">
      {{ error }}
      <button type="button" class="small" :disabled="locked" @click="loadProfiles">重新载入配置</button>
    </p>
    <div v-if="estimate && !running" class="entry stack">
      <div class="row wrap between tight">
        <strong>待分析 {{ estimate.chapters }} / {{ estimate.total }} 章</strong>
        <small>已跳过 {{ estimate.skipped }} 章</small>
      </div>
      <template v-if="estimate.calls">
        <p>
          {{ estimate.model }} · {{ estimate.characters.toLocaleString() }} 字 · 预计
          {{ estimate.calls }} 次请求
        </p>
        <p class="tip">
          基础用量约为输入 {{ estimate.input_tokens.toLocaleString() }}、输出
          {{ estimate.output_tokens.toLocaleString() }} 个 token。查阅记忆和重试会增加用量。
        </p>
        <p v-if="estimate.cached_calls" class="tip">
          已保存 {{ estimate.cached_calls }} 段提取结果，前文未变时可跳过，以上按全部提取估算。
        </p>
        <details>
          <summary>前文检索与请求上限</summary>
          <small
            >每批可查询前文记忆、待审线索和原文引句，最多 {{ estimate.tool_rounds }} 轮，累计返回最多
            {{ estimate.memory_chars.toLocaleString() }} 个字符。本次提取最多
            {{ estimate.max_calls }} 次请求，计入协议兼容重试最多
            {{ estimate.max_attempts }} 次。实际费用以服务商账单为准。</small
          >
        </details>
        <details>
          <summary>按供应商单价估算费用</summary>
          <div class="bounds">
            <label
              >输入单价<input
                v-model.number="inputPrice"
                type="number"
                min="0"
                step="any"
                placeholder="每百万 token"
            /></label>
            <label
              >输出单价<input
                v-model.number="outputPrice"
                type="number"
                min="0"
                step="any"
                placeholder="每百万 token"
            /></label>
          </div>
          <small aria-live="polite">{{
            cost == null
              ? '请按同一币种填写每百万 token 的单价'
              : '估算费用约 ' +
                cost.toLocaleString(undefined, { maximumSignificantDigits: 5 }) +
                '，币种同单价'
          }}</small>
        </details>
      </template>
      <p v-if="affected?.pending">
        待复核 {{ affected.pending }} 章<span v-if="affected.chapters?.length"
          >（{{ affected.chapters.map(chapterTitle).join('、')
          }}{{ affected.pending > affected.chapters.length ? '等' : '' }}）</span
        >。
        <small v-if="!affected.budget">如需复核，请勾选「复核受影响章节」后重新估算。</small>
      </p>
      <template v-if="hasAnalysisWork(estimate)">
        <p v-if="estimate.resume_drafts">
          继续审核 {{ estimate.resume_chapters }} 章的 {{ estimate.resume_drafts }} 条草稿（{{
            estimate.resume_calls
          }}
          批），无需重新提取。
        </p>
        <p v-if="estimate.review?.max_calls" class="tip">
          {{ reviewModes[estimate.review.mode] }} · {{ estimate.review.model }} · 最多
          {{ estimate.review.max_calls }} 次审核请求，未计入提取用量和费用估算。{{
            reviewBudget(estimate.review)
          }}其他旧草稿可到「审核中心 → 剧情记忆」单独审核。
        </p>
        <p v-if="affected?.max_calls" class="tip">
          增量复核 · {{ affected.model }} · 独立上限
          {{ affected.max_calls }} 次请求，包含所选范围内运行期间新增的受影响章节，费用另计。
        </p>
        <button v-if="!invalid" class="primary" :disabled="locked" @click="analyze">
          <Sparkles />{{ startLabel }}
        </button>
      </template>
      <p class="tip" v-else-if="!affected?.pending">
        {{
          estimate.total
            ? '选中的章节都已分析，可以到「审核中心 → 剧情记忆」核对草稿。'
            : '所选范围内没有可分析的原文。'
        }}
      </p>
    </div>
    <p v-if="chapter != null" class="tip">「翻译选项」中的译后自动提取沿用翻译模型，调用单独计费。</p>
  </div>
</template>

<style scoped>
.bounds {
  display: grid;
  gap: 10px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
</style>
