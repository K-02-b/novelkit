<script>
// Last local report in this tab only. Never persist manuscript excerpts in browser storage.
let lastScan = null
</script>
<script setup>
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { ArrowLeft, FileCheck2, ScanSearch, LoaderCircle } from '@lucide/vue'
import { workPath, request, post, notify, usePreference } from '../api'
import { running } from '../jobs'
const props = defineProps({ work: String, chapter: Object })
const emit = defineEmits(['jump', 'saved', 'top'])
const path = workPath(props.work, '/review')
const insights = computed(() => props.chapter.insights)
const candidate = shallowRef(null)
const loading = ref(false)
const writing = ref(false)
const error = ref('')
const draft = ref('')
const preferredView = usePreference('review.comparison', 'changes', {
  scope: () => props.work,
  choices: ['changes', 'source', 'before'],
})
const initial = computed(() =>
  candidate.value ? !candidate.value.before?.trim() : !props.chapter.en_paragraphs,
)
// The first translation has no comparison baseline. Leave the book's saved view intact.
const show = computed(() => (initial.value ? 'source' : preferredView.value))
const report = shallowRef(null)
const count = ref(0)
const scanning = ref(false)
const index = ref(0)
const filter = ref('')
let controller
if (lastScan?.work === props.work && lastScan?.memory === insights.value?.memory_version) {
  report.value = lastScan
  filter.value = lastScan.filter || ''
  index.value = lastScan.index || 0
}
function currentResults() {
  const state = report.value
  if (!state) return
  if (state.memory !== insights.value?.memory_version) {
    report.value = null
    lastScan = null
    return
  }
  const page = props.chapter
  const record = state.results.find((i) => i.chapter === page.num)
  if (record) {
    record.version = page.version
    record.issues = insights.value.issues
    record.pending = insights.value.pending.length
    record.initial = !page.en_paragraphs
    report.value = { ...state }
  }
}
currentResults()
watch(() => props.chapter, currentResults)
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
    lastScan.filter = filter.value
    lastScan.index = index.value
  }
})
function move(step) {
  index.value += step
  emit('top')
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
  filter.value = ''
  index.value = 0
  controller = new AbortController()
  const state = { work: props.work, memory: insights.value.memory_version, results: [], total: 0 }
  let after = -1
  try {
    do {
      const data = await request(path + '/scan?after=' + after, { signal: controller.signal })
      if (data.memory_version !== state.memory) throw new Error('扫描期间本书记忆有改动，请刷新后重试')
      state.results.push(...data.chapters)
      state.total = data.total
      count.value = state.results.length
      after = data.next
    } while (after !== null)
    lastScan = state
    report.value = state
  } catch (e) {
    if (!controller.signal.aborted) error.value = e.message
  } finally {
    scanning.value = false
  }
}
function canLeave() {
  if (writing.value) return false
  return (
    !candidate.value ||
    draft.value === candidate.value.after ||
    confirm('放弃未保存的候选稿修改？原始候选仍会保留。')
  )
}
defineExpose({ canLeave })
function back() {
  if (!canLeave()) return
  candidate.value = null
  error.value = ''
  emit('top')
}
async function compare(item) {
  error.value = ''
  loading.value = true
  try {
    const current = await request(path + '/' + props.chapter.num + '/' + item.id)
    if (current.version !== props.chapter.version) throw new Error('章节已变动，请先刷新')
    candidate.value = current
    draft.value = current.after
    emit('top')
  } catch (e) {
    error.value = e.message
    emit('top')
  } finally {
    loading.value = false
  }
}
async function finish(action) {
  const value = candidate.value
  const accept = action === 'accept'
  const first = initial.value
  const text = first
    ? accept
      ? '将编辑后的初译保存为本章正式译文？仅保存正文，不导入模型生成的术语。'
      : '忽略这份初译？不会保存本章译文或刚才的编辑。初译原文件保留在 .pending 目录。'
    : accept
      ? '已核对完整译文？将保存编辑后的整章译文，已有译文会先备份。本次不会导入模型生成的术语。'
      : '保留现有译文并从待核对列表移除候选稿？候选原文件会保留在 .pending 目录。'
  if (!confirm(text)) return
  writing.value = true
  error.value = ''
  try {
    const data = await post(path + '/' + props.chapter.num + '/' + value.id, {
      action,
      version: value.version,
      text: accept ? draft.value : undefined,
    })
    writing.value = false
    candidate.value = null
    if (first) notify(accept ? '已保存本章初译' : '已忽略初译，未保存译文')
    else notify(accept ? '已保存核对后的译文' : '已保留原稿')
    emit('saved', data.changed)
  } catch (e) {
    error.value = e.message
    emit('top')
  } finally {
    writing.value = false
  }
}
const differences = computed(() => {
  if (!candidate.value) return []
  const split = (s) => s.split(/\r?\n/).filter((l) => l.trim())
  const before = split(candidate.value.before),
    after = split(draft.value)
  if (before.length !== after.length) return null
  return before.flatMap((line, i) =>
    line === after[i] ? [] : [{ before: line, after: after[i], id: i + 1 }],
  )
})
</script>
<template>
  <div class="stack">
    <p v-if="error" role="alert" class="alert">{{ error }}</p>
    <template v-if="candidate">
      <div class="stack tight">
        <div class="row wrap between">
          <button class="small ghost" @click="back"><ArrowLeft />返回校对</button>
          <strong>{{ initial ? '初译待确认' : '核对候选稿' }}</strong>
        </div>
        <p class="warn">{{ candidate.reason }}</p>
        <small v-if="initial">中文原文</small>
        <div v-else class="row tight wrap">
          <button
            v-for="(label, id) of { changes: '看改动', source: '中文原文', before: '原译文' }"
            :key="id"
            class="small"
            :aria-pressed="show === id"
            @click="preferredView = id"
          >
            {{ label }}
          </button>
        </div>
        <template v-if="show === 'changes' && differences">
          <p class="tip">英文 {{ differences.length }} 段有变化 · 按非空段顺序比较</p>
          <div class="change-list stack tight">
            <div class="entry stack" v-for="line in differences" :key="line.id">
              <small>英文第 {{ line.id }} 段</small>
              <p class="en">
                <del>{{ line.before }}</del>
              </p>
              <p class="en">
                <ins>{{ line.after }}</ins>
              </p>
            </div>
          </div>
        </template>
        <template v-else>
          <p v-if="show === 'changes'" class="tip">段数已变化，请对照下方原译文核对整章。</p>
          <p class="pair change-list">
            {{ show === 'source' ? candidate.original : candidate.before }}
          </p>
        </template>
        <label
          >{{ initial ? '初译' : '候选译文' }} · 可编辑整章
          <textarea v-model="draft" aria-label="候选译文" class="en" rows="8" :readonly="writing" />
        </label>
        <p class="tip">仅保存译文，不写入模型生成的术语。候选原文件保留在 .pending 目录。</p>
        <div class="row wrap between">
          <button :disabled="writing" @click="finish('dismiss')">
            {{ initial ? '忽略初译' : '保留原稿' }}
          </button>
          <button
            class="primary"
            :disabled="writing || !!running || !draft.trim()"
            @click="finish('accept')"
          >
            {{ initial ? '采用初译' : '采用核对稿' }}
          </button>
        </div>
      </div>
    </template>
    <template v-else>
      <div v-if="insights?.pending.length" class="stack tight">
        <strong v-if="initial" class="warn">初译待确认 · {{ insights.pending.length }} 份</strong>
        <strong v-else class="warn">有 {{ insights.pending.length }} 份候选稿未写回</strong>
        <p v-if="initial" class="tip">
          初译暂存在 .pending 目录。请对照中文原文，采用后才会保存为正式译文。
        </p>
        <div class="entry row wrap" v-for="item in insights.pending" :key="item.id">
          <div class="flex">
            <p>{{ item.reason }}</p>
            <small>{{ item.file }}</small>
          </div>
          <button class="small" :disabled="loading || scanning" @click="compare(item)">
            {{ initial ? '核对初译' : '对比候选稿' }}
          </button>
        </div>
      </div>
      <div class="stack tight">
        <div class="row wrap between">
          <strong>本地校对 · 不调用模型</strong>
          <button v-if="!scanning" :disabled="loading" @click="scan">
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
              <strong>第 {{ r.chapter }} 章 · {{ r.issues.length }} 行</strong>
              <button
                v-if="r.pending"
                class="small"
                @click="$emit('jump', { number: r.chapter, version: r.version })"
              >
                核对 {{ r.pending }} 份{{ r.initial ? '初译' : '候选稿' }}
              </button>
            </div>
            <button
              class="small row-result"
              v-for="item in r.issues"
              :key="item.row"
              @click="$emit('jump', { number: r.chapter, row: item.row, version: r.version })"
            >
              <span>第 {{ item.row }} 行 · {{ item.reasons.join(' · ') }}</span
              ><small class="truncate">{{ item.zh }}</small>
            </button>
          </div>
          <div v-if="groups.length > 12" class="row between">
            <button class="small" :disabled="index === 0" @click="move(-12)">上一页</button>
            <small>{{ index + 1 }}–{{ index + visible.length }} / {{ groups.length }}</small>
            <button class="small" :disabled="index + 12 >= groups.length" @click="move(+12)">
              下一页
            </button>
          </div>
          <small>显示此标签页上次扫描的结果。编辑其他章节或术语后，请重新扫描。</small>
        </div>
      </div>
      <div v-if="chapter.en_paragraphs || !insights?.pending.length" class="stack tight">
        <strong class="row tight"><FileCheck2 />本章 · {{ insights?.issues.length }} 行提示</strong>
        <p class="tip" v-if="insights?.warning">{{ insights.warning }}</p>
        <p class="pair" v-else-if="!chapter.en_paragraphs">翻译后可在这里核对本章。</p>
        <p class="info" v-else-if="!insights?.issues.length">本章未触发本地检查规则。</p>
        <div class="entry stack" v-for="item in insights?.issues" :key="item.row">
          <div class="row wrap between">
            <strong class="warn flex">{{ item.reasons.join(' · ') }}</strong>
            <button
              class="small"
              @click="$emit('jump', { number: chapter.num, row: item.row, version: chapter.version })"
            >
              查看第 {{ item.row }} 行
            </button>
          </div>
          <p>{{ item.zh }}</p>
          <p class="en">{{ item.en }}</p>
        </div>
      </div>
    </template>
  </div>
</template>
<style scoped>
.change-list {
  max-height: 30dvh;
  overflow: auto;
}
.change-list del {
  color: var(--danger);
}
.change-list ins {
  color: var(--accent);
  text-decoration: none;
}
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
