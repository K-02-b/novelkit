<script>
// Keep the local scan report and its manuscript excerpts in memory only.
let lastScan = null
</script>
<script setup>
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ScanSearch, LoaderCircle } from '@lucide/vue'
import { workPath, request } from '../api'
import { bookRoute, chapterTitle } from '../book'
import { inspectStory } from '../storyVisit'
import { analysisRoute } from '../workSections'

const props = defineProps({
  work: { type: String, required: true },
  chapter: Object,
  loading: Boolean,
})
const scanning = defineModel('scanning', { type: Boolean, default: false })
const emit = defineEmits(['jump', 'top'])
const router = useRouter()
const route = useRoute()
const path = workPath(props.work, '/review')
const error = ref('')
const count = ref(0)
const panel = ref(null)
const report = shallowRef(lastScan?.work === props.work ? lastScan : null)
const filter = ref(report.value?.filter || '')
const index = ref(report.value?.index || 0)
let controller

function currentResults(page) {
  const state = report.value
  if (!state || !page) return
  if (state.memory !== page.insights?.memory_version) {
    report.value = null
    lastScan = null
    return
  }
  const record = state.results.find((i) => i.chapter === page.num)
  if (record) {
    record.version = page.version
    record.issues = page.insights.issues
    record.pending = page.insights.pending.length
    record.initial = !page.en_paragraphs
    report.value = { ...state }
  }
}
watch(() => props.chapter, currentResults, { immediate: true })
// After editing a chapter or accepting a draft, refresh just its part of the
// last report. A new scan or unmount supersedes this read.
if (!props.chapter && report.value?.visited != null) {
  const state = report.value
  controller = new AbortController()
  const signal = controller.signal
  request(workPath(props.work, '/chapter/' + state.visited), { signal })
    .then((page) => {
      if (signal.aborted || report.value !== state) return
      delete state.visited
      currentResults(page)
    })
    .catch((e) => {
      if (!signal.aborted) error.value = e.message
    })
}
const groups = computed(() => {
  const text = filter.value.trim().toLowerCase()
  return (report.value?.results || []).flatMap((r) => {
    const chapter = !text || String(r.chapter).includes(text)
    const matches = '候选稿'.includes(text) || (r.initial && '初译待确认'.includes(text))
    const pending = chapter || matches ? r.pending : 0
    const issues = chapter
      ? r.issues
      : r.issues.filter((i) => [i.zh, i.en, ...i.reasons].join(' ').toLowerCase().includes(text))
    return pending || issues.length ? [{ ...r, pending, issues }] : []
  })
})
const visible = computed(() => groups.value.slice(index.value, index.value + 12))
watch(filter, () => {
  index.value = 0
})
watch(
  () => groups.value.length,
  (size) => {
    if (index.value >= size) index.value = Math.max(0, Math.floor((size - 1) / 12) * 12)
  },
  { immediate: true },
)
onScopeDispose(() => {
  if (report.value && lastScan?.results === report.value.results) {
    lastScan = { ...report.value, filter: filter.value, index: index.value }
  }
})
function move(step) {
  index.value += step
  if (props.chapter) emit('top')
  else panel.value?.scrollIntoView({ block: 'start' })
}
function jump(entry, row) {
  const point = { number: entry.chapter, row, version: entry.version }
  if (props.chapter) return emit('jump', point)
  report.value.visited = entry.chapter
  if (row) {
    inspectStory(router, props.work, { ...point, storyState: { view: 'proofread' } })
  } else {
    router.push({
      ...bookRoute(props.work, 'reader', entry.chapter),
      query: { inspect: 'review', revision: entry.version, proofread: '1' },
    })
  }
}
function backToReport() {
  const target = analysisRoute(props.work, 'memory', 'proofread')
  if (history.state.back === router.resolve(target).fullPath) router.back()
  else router.push(target)
}
function cancel() {
  controller?.abort()
}
onScopeDispose(cancel)
async function scan() {
  if (scanning.value) return
  scanning.value = true
  error.value = ''
  count.value = 0
  controller?.abort()
  controller = new AbortController()
  const state = {
    work: props.work,
    memory: props.chapter?.insights?.memory_version,
    results: [],
    total: 0,
  }
  let after = -1
  try {
    do {
      const data = await request(path + '/scan?after=' + after, { signal: controller.signal })
      if (controller.signal.aborted) return
      state.memory ??= data.memory_version
      if (data.memory_version !== state.memory) throw new Error('扫描期间本书记忆有改动，请刷新后重试')
      state.results.push(...data.chapters)
      state.total = data.total
      count.value = state.results.length
      after = data.next
    } while (after !== null)
    filter.value = ''
    index.value = 0
    lastScan = state
    report.value = state
  } catch (e) {
    if (!controller.signal.aborted) error.value = e.message
  } finally {
    scanning.value = false
  }
}
</script>
<template>
  <button class="inline" v-if="chapter && route.query.proofread && report" @click="backToReport">
    返回全书校对
  </button>
  <div v-else ref="panel" class="stack tight">
    <p v-if="error" role="alert" class="alert">{{ error }}</p>
    <div class="row wrap between">
      <strong>本地校对 · 不调用模型</strong>
      <button v-if="!scanning" :class="{ primary: !chapter }" :disabled="loading" @click="scan">
        <ScanSearch />{{ report ? '重新扫描全书' : '扫描全书' }}
      </button>
      <button v-else @click="cancel"><LoaderCircle class="spin" />已扫 {{ count }} 章 · 停止</button>
    </div>
    <p class="tip">
      检查已译段的数字、单位、否定与推测、代词、译名和明显漏译。提示可能误报，请按上下文判断。
    </p>
    <div class="entry stack" v-if="report && !scanning">
      <strong class="result-count"
        >已扫描 {{ report.results.length }} 章 · {{ groups.length }} 章待核对{{
          filter ? '（已筛选）' : ''
        }}</strong
      >
      <input
        v-if="report.results.length"
        type="search"
        v-model="filter"
        aria-label="筛选全书校对"
        placeholder="查章号、译名、提示、初译或候选稿"
      />
      <p v-if="!groups.length" class="tip">
        {{ filter ? '没有符合条件的提示' : '本次没有发现规则命中的问题' }}
      </p>
      <div v-for="r in visible" :key="r.chapter" class="stack tight scan-result">
        <div class="row wrap between">
          <strong>{{ chapterTitle(r.chapter) }} · {{ r.issues.length }} 行</strong>
          <button v-if="r.pending" class="small" @click="jump(r)">
            核对 {{ r.pending }} 份{{ r.initial ? '初译' : '候选稿' }}
          </button>
        </div>
        <button
          class="small row-result"
          v-for="item in r.issues"
          :key="item.row"
          @click="jump(r, item.row)"
        >
          <span>第 {{ item.row }} 行 · {{ item.reasons.join(' · ') }}</span
          ><small class="truncate">{{ item.zh }}</small>
        </button>
      </div>
      <div v-if="groups.length > 12" class="row between">
        <button class="small" :disabled="index === 0" @click="move(-12)">上一页</button>
        <small>{{ index + 1 }}–{{ index + visible.length }} / {{ groups.length }}</small>
        <button class="small" :disabled="index + 12 >= groups.length" @click="move(+12)">下一页</button>
      </div>
      <small>显示此标签页上次扫描的结果。编辑其他章节或术语后，请重新扫描。</small>
    </div>
  </div>
</template>
<style scoped>
.scan-result {
  border-top: 1px solid var(--line);
  padding-top: 10px;
}
.row-result {
  height: auto;
  min-width: 0;
  flex-direction: column;
  align-items: flex-start;
  text-align: left;
  white-space: normal;
}
.row-result small {
  max-width: 100%;
}
</style>
