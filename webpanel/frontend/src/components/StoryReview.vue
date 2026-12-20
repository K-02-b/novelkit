<script setup>
import { computed, ref, watch } from 'vue'
import { Calculator, History, LoaderCircle, Sparkles } from '@lucide/vue'
import { request, workPath } from '../api'
import { chapterTitle } from '../book'
import { job, running, cancelJob, startJob } from '../jobs'
import {
  matchesReview,
  reviewConsent,
  reviewBudget,
  reviewDecisions,
  reviewRange,
  reviewModes,
  reviewPolicies,
  reviewSummary,
} from '../storyReview'
import { useStoryModels } from '../useStoryModels'
import TaskModel from './TaskModel.vue'
import ReviewOptions from './ReviewOptions.vue'
import ReviewTrace from './ReviewTrace.vue'
import StoryConflict from './StoryConflict.vue'

const props = defineProps({
  work: String,
  story: Object,
  selected: Array,
  reviewMode: String,
  disabled: Boolean,
  openReviews: Boolean,
  organize: Boolean,
})
const emit = defineEmits(['undo', 'started'])
const stage = props.organize ? 'organize' : 'review'
const action = props.organize ? '整理' : '审核'
const {
  [stage]: review,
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
} = useStoryModels(props.work, [stage])
const mode = computed(() => (props.organize ? 'organize' : props.reviewMode))
const scope = ref(props.organize ? 'all' : 'selected')
watch(
  mode,
  (value) => {
    if (value !== 'manual' && !credentials.value && !busy.value) loadProfiles()
    if (value === 'manual') scope.value = 'selected'
  },
  { immediate: true },
)
const start = ref(1)
const end = ref(1)
const force = ref(false)
const estimate = ref(null)
const blocked = computed(() => props.disabled || locked.value)
const reviewing = computed(
  () => running.value && job.current?.kind === 'story-' + stage && job.current.work === props.work,
)
const range = computed(() => reviewRange(scope.value, props.selected, start.value, end.value))
const batches = computed(() =>
  (props.story.review_batches || []).filter((entry) => (entry.mode === 'organize') === props.organize),
)
const batchId = ref('')
const current = computed(() => batches.value.find((b) => b.id === batchId.value) || batches.value[0])
const summary = computed(() => current.value && reviewSummary(current.value))
const previousFacts = computed(() => new Map(props.story.items.map((row) => [row.id, row])))
const showReasons = ref(false)
const limit = ref(20)
const explanations = computed(() =>
  showReasons.value && current.value
    ? props.story.items.filter((i) => i.review?.batch_id === current.value.id)
    : [],
)
watch(
  () => current.value?.id,
  () => {
    showReasons.value = false
    limit.value = 20
  },
)
const settings = computed(() => ({
  ...(!props.organize && { ...range.value, force: scope.value === 'selected' || force.value }),
  mode: mode.value,
  ...review.choice,
  profile_version: credentials.value?.version,
}))

watch(
  () => props.selected.length,
  (n, previous) => {
    if (!props.organize && n !== previous) scope.value = 'selected'
  },
)
watch([settings, refreshing, () => props.story.version, running], () => {
  estimate.value = null
})
function preview() {
  if (blocked.value || !range.value || review.error) return
  const options = settings.value
  const revision = props.story.version
  estimate.value = null
  load(
    (signal) =>
      request(workPath(props.work, '/review'), {
        method: 'POST',
        body: { ...options, action: 'estimate' },
        signal,
      }),
    (data) => {
      // A manual change in the queue can finish while the estimate is loading.
      if (settings.value !== options || props.story.version !== revision || running.value) return
      const plan = { mode: mode.value, ...data.estimate }
      if (plan.count && !matchesReview(mode.value, review.choice, plan)) {
        error.value = '未能核对所选模型和调用上限，请重新估算。'
        return
      }
      estimate.value = plan
    },
  )
}

async function submit() {
  const plan = estimate.value
  if (!plan?.count || blocked.value || !range.value || review.error) return
  const intro = props.organize
    ? `即将整理《${props.work}》的 ${plan.count} 条候选出处。`
    : `即将审核《${props.work}》的 ${plan.count} 条草稿。`
  const message = intro + '\n' + reviewConsent(plan, review.group)
  if (!confirm(message + '\n现在开始吗？')) return
  error.value = ''
  try {
    if (
      await startJob(props.work, 'review', {
        ...settings.value,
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

function originalValue(item) {
  const previous = item.revisions?.findLast(
    (step) =>
      step.actor === (props.organize ? 'organize' : 'ai') && step.action === item.review.decision,
  )?.before?.value
  return previous && previous !== item.value ? previous : ''
}

function undo(batch) {
  if (blocked.value || batch.undone) return
  const message = props.organize
    ? `撤销《${props.work}》本批 ${batch.merged} 条合并？恢复整理前的已确认记忆，已保存的译文不变。`
    : `撤销《${props.work}》本批 ${batch.count} 条 AI 审核结果？草稿将恢复到审核前的状态，已保存的译文不变。`
  if (confirm(message)) emit('undo', batch.id)
}
</script>

<template>
  <div class="stack tight">
    <section v-if="mode !== 'manual'" class="stack tight" :class="{ 'review-box': organize }">
      <template v-if="organize">
        <strong>全书记忆整理</strong>
        <small>{{ reviewPolicies.organize }}</small>
      </template>
      <div class="stack">
        <span v-if="!credentials && busy" class="quiet">正在读取配置…</span>
        <template v-if="credentials">
          <TaskModel
            v-if="organize"
            kind="organize"
            :model-value="review.choice"
            :following="review.following"
            :groups="groups"
            :disabled="blocked"
            :refreshing-id="refreshing"
            @refresh="refreshModels"
            @update:model-value="review.select"
            @default="review.select(null)"
          />
          <ReviewOptions
            v-else
            :model-value="mode"
            standalone
            :review="review"
            :groups="groups"
            :disabled="blocked"
            :refreshing="refreshing"
            @refresh="refreshModels"
          />
          <small v-if="note" role="status">{{ note }}</small>
          <fieldset v-if="!organize" :disabled="blocked" class="stack tight">
            <label v-if="!selected.length" class="row tight">
              审核范围
              <select v-model="scope" class="flex" aria-label="审核范围">
                <option value="selected">当前勾选的 {{ selected.length }} 条</option>
                <option value="range">指定范围</option>
              </select>
            </label>
            <div v-if="scope === 'range'" class="row">
              <label class="flex"
                >起始章<input v-model.number="start" type="number" min="0" max="999999999"
              /></label>
              <label class="flex"
                >结束章<input v-model.number="end" type="number" min="0" max="999999999"
              /></label>
            </div>
            <small v-if="!range" class="warn">{{
              scope === 'selected'
                ? '请勾选要审核的草稿，或点击全选。'
                : '章号须为非负整数，结束章不能早于起始章。'
            }}</small>
            <small v-else-if="scope === 'range'">按原文章号处理全部待审草稿，不受列表筛选影响。</small>
            <small v-if="scope === 'selected' && selected.length"
              >勾选的草稿中，AI 此前留给人工的也会重新审核。</small
            >
            <label v-if="scope === 'range'" class="check"
              ><input type="checkbox" v-model="force" />重新审核 AI 留给人工的草稿</label
            >
          </fieldset>
          <div v-if="!running" class="stack tight">
            <template v-if="estimate">
              <template v-if="organize">
                <strong v-if="estimate.count"
                  >{{ estimate.groups }} 个主题 · 核对 {{ estimate.count }} 条后续出处 · 预计
                  {{ estimate.calls }} 次请求</strong
                >
                <strong v-else>暂无需要合并的同主题记忆。</strong>
                <small v-if="estimate.protected"
                  >保护
                  {{ estimate.protected }} 条记录，包括人工编辑、有版本依赖或限定视角的记忆。</small
                >
              </template>
              <strong v-else>待审 {{ estimate.count }} 条 · 预计 {{ estimate.calls }} 次请求</strong>
              <small v-if="!organize && estimate.protected"
                >跳过 {{ estimate.protected }} 条人工记录、偏好或依据失效的草稿。</small
              >
              <small v-if="estimate.skipped"
                >已跳过 {{ estimate.skipped }} 条需人工核实的草稿。
                勾选重新审核后再估算即可，无需重新提取。</small
              >
              <small v-if="estimate.count"
                >基础用量约为输入 {{ estimate.input_tokens.toLocaleString() }}、输出
                {{ estimate.output_tokens.toLocaleString() }} 个 token。{{ reviewBudget(estimate)
                }}{{ organize ? '' : '查证和重试会增加用量，' }}最多
                {{ estimate.max_calls }} 次请求，实际用量以服务商账单为准。</small
              >
            </template>
            <button
              v-if="estimate?.count"
              :disabled="blocked || !!review.error"
              class="primary"
              @click="submit"
            >
              <Sparkles />开始{{ action }} {{ estimate.count }} 条
            </button>
            <div class="row wrap tight" v-else>
              <button :disabled="blocked || !range || !!review.error" @click="preview">
                <LoaderCircle v-if="busy" class="spin" /><Calculator v-else />估算{{ action }}用量
              </button>
              <small>本地计算，不调用模型</small>
            </div>
          </div>
        </template>
        <p v-if="error" class="alert" role="alert">
          {{ error }}
          <button class="small" :disabled="blocked" @click="loadProfiles">重新载入配置</button>
        </p>
      </div>
    </section>
    <div class="row wrap between info" role="status" v-if="reviewing">
      <span class="row tight"><LoaderCircle class="spin" />正在{{ action }}本书，离开后会继续运行</span>
      <button class="small" @click="cancelJob">停止{{ action }}</button>
    </div>
    <details v-if="current" class="review-box" :open="openReviews">
      <summary>
        <History :size="15" /> {{ action }}记录 <small>最近 {{ batches.length }} 批</small>
      </summary>
      <div class="stack tight">
        <label v-if="batches.length > 1" class="row tight">
          {{ action }}批次
          <select class="flex" :value="current.id" @change="batchId = $event.target.value">
            <option v-for="entry in batches" :key="entry.id" :value="entry.id">
              {{ entry.time.slice(5, 19).replace('T', ' ') }}
            </option>
          </select>
        </label>
        <div class="row wrap tight between">
          <strong v-if="organize">合并 {{ current.merged }} 条重复出处</strong>
          <strong v-else>{{ reviewModes[current.mode] }} · {{ current.count }} 条</strong>
          <small v-if="current.undone">已撤销</small>
          <button v-else class="small" :disabled="blocked" @click="undo(current)">撤销本批</button>
        </div>
        <small>{{ current.time.replace('T', ' ') }} · {{ current.model }}</small>
        <div v-if="!organize" class="row wrap tight between">
          <strong>自动处理率 {{ summary.rate }}</strong>
          <span :class="{ warn: current.pending && !current.undone }"
            >需人工 {{ current.pending }} 条</span
          >
        </div>
        <div v-if="!organize && summary.handled" class="row wrap tight">
          <small v-for="detail in summary.details" :key="detail">{{ detail }}</small>
        </div>
        <ReviewTrace
          v-if="current.trace"
          :key="current.id"
          :batch="current.id"
          :work="work"
          :trace="current.trace"
        />
        <button
          v-if="!current.undone"
          class="inline"
          :aria-expanded="showReasons"
          @click="showReasons = !showReasons"
        >
          {{ showReasons ? '收起' : '查看' }}{{ action }}理由
        </button>
        <div v-if="showReasons && !current.undone" class="stack tight">
          <small v-if="explanations.length !== current.count"
            >后续已人工处理或重新审核的记录不再列出。</small
          >
          <div class="pair stack tight" v-for="item in explanations.slice(0, limit)" :key="item.id">
            <small
              >{{ chapterTitle(item.chapter) }} · {{ item.subject }} ·
              {{ reviewDecisions[item.review.decision] }}</small
            >
            <small v-if="item.target_id && previousFacts.has(item.target_id)">
              {{ organize ? '主记录' : '上版' }} ·
              {{ chapterTitle(previousFacts.get(item.target_id).revealed) }} ·
              {{ previousFacts.get(item.target_id).value }}
            </small>
            <small v-if="originalValue(item)">修改前 · {{ originalValue(item) }}</small>
            <span>{{ item.value }}</span>
            <small>{{ item.review.reason }}</small>
            <StoryConflict :records="item.review.conflicts" />
          </div>
          <button v-if="limit < explanations.length" class="small" @click="limit += 20">
            更多理由 · 还有 {{ explanations.length - limit }} 条
          </button>
        </div>
      </div>
    </details>
  </div>
</template>

<style scoped>
.review-box {
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 10px 12px;
}
.review-box > summary {
  color: var(--accent);
  font-size: 14px;
}
.review-box > summary small {
  margin-left: 6px;
}
.inline {
  align-self: start;
  font-size: 13px;
}
</style>
