<script setup>
import { computed, ref, watch } from 'vue'
import { Calculator, LoaderCircle, Sparkles, Square } from '@lucide/vue'
import { request, useLoader, workPath } from '../api'
import { cancelJob, job, running, startJob } from '../jobs'
import { analysisCost, chapterRange } from '../story'

const props = defineProps({ work: String, chapter: Number })
const emit = defineEmits(['started'])
const scope = ref('all')
const start = ref(props.chapter)
const end = ref(props.chapter)
const force = ref(false)
const estimate = ref(null)
const inputPrice = ref('')
const outputPrice = ref('')
const { busy, error, load } = useLoader()
const cost = computed(() => analysisCost(estimate.value, inputPrice.value, outputPrice.value))
const range = computed(() => chapterRange(scope.value, props.chapter, start.value, end.value))
const analyzing = computed(
  () => running.value && job.current?.work === props.work && job.current?.kind === 'observe',
)
watch([range, force], () => {
  estimate.value = null
  error.value = ''
})
function preview() {
  if (!range.value || busy.value || running.value) return
  estimate.value = null
  const body = { ...range.value, force: force.value, action: 'estimate' }
  load(
    (signal) => request(workPath(props.work, '/observer'), { method: 'POST', body, signal }),
    (data) => {
      estimate.value = data.estimate
    },
  )
}
async function analyze() {
  const plan = estimate.value
  if (!plan?.calls || !range.value || busy.value || running.value) return
  const summary = plan.chapters + ' 章中文原文，共 ' + plan.characters.toLocaleString() + ' 字'
  if (
    !confirm(
      '将' +
        summary +
        '发送给当前模型 ' +
        plan.model +
        '，预计调用 ' +
        plan.calls +
        ' 次，可能产生费用。结果需审核后才能用于翻译。现在开始吗？',
    )
  )
    return
  error.value = ''
  try {
    if (
      await startJob(props.work, 'observer', {
        ...range.value,
        force: force.value,
        action: 'start',
        consent: true,
        version: plan.version,
      })
    ) {
      estimate.value = null
      job.expanded = true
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
      <strong>从中文原文提取剧情</strong>
      <p class="tip">
        逐章提取人物、关系和事件。自动跳过原文未变的已分析章节，停止后可按原范围继续。草稿须经审核才会用于翻译。
      </p>
    </div>
    <form @submit.prevent="preview">
      <fieldset class="stack tight" :disabled="busy || running">
        <label class="row tight"
          >分析范围
          <select class="flex" aria-label="分析范围" v-model="scope">
            <option value="all">全书</option>
            <option value="current">本章</option>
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
        <div class="row wrap tight" v-if="!estimate || !estimate.calls">
          <button type="submit" :class="{ primary: !estimate }" :disabled="!range">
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
            analyzing ? '正在分析本书，关闭窗口后继续运行' : '请等当前任务完成再分析'
          }}</span
        >
        <button v-if="analyzing" class="small" @click="cancelJob"><Square />停止分析</button>
      </div>
      <small v-if="analyzing">{{ job.log.trim().split('\n').at(-1) }}</small>
    </div>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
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
          预计输入 {{ estimate.input_tokens.toLocaleString() }}、输出
          {{ estimate.output_tokens.toLocaleString() }} 个 token。实际费用以模型服务商账单为准。
        </p>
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
        <button class="primary" @click="analyze"><Sparkles />开始分析 {{ estimate.chapters }} 章</button>
      </template>
      <p class="tip" v-else>
        {{
          estimate.total
            ? '选中的章节都已分析，可以到「待审核」核对草稿。'
            : '所选范围内没有可分析的原文。'
        }}
      </p>
    </div>
    <p class="tip">也可以在「翻译选项」开启本章翻译后自动提取，模型调用将单独计费。</p>
  </div>
</template>

<style scoped>
.bounds {
  display: grid;
  gap: 10px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
</style>
