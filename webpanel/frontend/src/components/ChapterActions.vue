<script setup>
import { ref, reactive, computed, watch, onScopeDispose } from 'vue'
import {
  ChevronDown,
  Sparkles,
  NotebookPen,
  Languages,
  ListChecks,
  Trash2,
  Plus,
  PencilLine,
  Save,
} from '@lucide/vue'
import { notify, report, request, workPath, post, usePreference, useLoader } from '../api'
import { running, startJob } from '../jobs'
import { bookRoute, glossaryRows } from '../book'
const props = defineProps({ work: String, chapter: Object, disabled: Boolean })
const emit = defineEmits(['add', 'delete'])
const selected = defineModel('selected', { type: Set, required: true })
const picking = defineModel('picking', { type: Boolean, required: true })
const open = usePreference('actionsOpen', !window.matchMedia('(max-width:720px)').matches)
const rag = usePreference('rag', true)
const ragScope = usePreference('ragScope', 'all')
const ragAsk = usePreference('ragAsk', true)
const ignoreDraft = ref(false)
const rebuild = ref(false)
const pending = ref(false)
const needsKey = ref(false)
let disposed = false
onScopeDispose(() => {
  disposed = true
})
const canRefine = computed(() => props.chapter.en_paragraphs > 0 && props.chapter.zh_paragraphs > 0)
const disabled = computed(() => pending.value || running.value || props.disabled)
const count = computed(() => selected.value.size)
const termCount = computed(() => glossaryRows(props.chapter.glossary, props.chapter.num).length)
const path = workPath(props.work, '/snippets')
const { error, load } = useLoader()
const kinds = ref([])
const snippets = reactive({})
const saved = reactive({})
const snippetTab = ref('translate')
const saving = ref(false)
let queue = Promise.resolve()
function fetchPrompts() {
  load(
    (signal) => request(path, { signal }),
    (data) => {
      kinds.value = data.kinds
      Object.assign(saved, data.snippets)
      Object.assign(snippets, data.snippets)
    },
  )
}
fetchPrompts()

// A blur immediately before a job click must not let the CLI see an old instruction.
function savePrompt(kind) {
  const snapshot = snippets[kind]
  queue = queue
    .catch(() => {})
    .then(async () => {
      if (snapshot === undefined || snapshot === saved[kind]) return
      saving.value = true
      try {
        await post(path, { kind, text: snapshot })
        saved[kind] = snapshot
      } finally {
        saving.value = false
      }
    })
  return queue
}
function saveCurrent() {
  savePrompt(snippetTab.value).catch(report)
}
function reset() {
  selected.value = new Set()
  picking.value = false
  ignoreDraft.value = false
  rebuild.value = false
}
watch(() => props.chapter.version, reset)
watch(picking, (enabled) => {
  if (!enabled) selected.value = new Set()
})

async function run(kind) {
  if (disabled.value) return
  const { num, version, has_translated } = props.chapter
  const translating = kind === 'translate'
  const rows = [...selected.value].sort((a, b) => a - b)
  if (kind === 'retranslate' && !rows.length) return
  const scope = rows.length ? `选中的 ${rows.length} 段` : '整章'
  if (translating && (has_translated || rebuild.value)) {
    if (
      !confirm(
        '确定翻译整章？' +
          (has_translated ? '将备份并替换现有译文。' : '') +
          (rebuild.value ? '会重建本章自动生成的术语。' : ''),
      )
    )
      return
  } else if (
    !translating &&
    !confirm(`确定${kind === 'refine' ? '精修' : '重译'}${scope}？将先备份原译文。`)
  )
    return
  const body = {
    chapter: num,
    version,
    rag: rag.value,
    rag_scope: ragScope.value,
    rag_ask: ragAsk.value,
  }
  if (translating) Object.assign(body, { force: has_translated, rebuild_glossary: rebuild.value })
  else Object.assign(body, { rows, ignore_draft: kind === 'refine' && ignoreDraft.value })
  pending.value = true
  try {
    await savePrompt(kind)
    const credentials = await request('/api/settings/credentials')
    if (disposed || props.chapter.version !== version) return
    needsKey.value = !credentials.keys.API_KEY.configured
    if (needsKey.value) return
    if (await startJob(props.work, kind, body)) reset()
  } catch (e) {
    report(e)
  } finally {
    pending.value = false
  }
}
</script>
<template>
  <section class="card actions">
    <div class="row between wrap tight">
      <button class="ghost action-toggle" :aria-expanded="open" @click="open = !open">
        <ChevronDown :class="{ flip: open }" />本章操作 <small v-if="count">已选 {{ count }} 段</small>
      </button>
      <div class="row wrap tight">
        <RouterLink
          class="button small ghost"
          :to="{ name: 'styles', query: { work, chapter: chapter.num } }"
          ><NotebookPen />文风参考</RouterLink
        >
        <button class="ghost small" @click="$emit('add')"><Plus />指定术语</button>
        <RouterLink class="button small ghost" :to="bookRoute(work, 'edit', chapter.num)"
          ><PencilLine />编辑本章</RouterLink
        >
        <button class="small danger ghost" :disabled="disabled" @click="$emit('delete')">
          <Trash2 />删除本章
        </button>
      </div>
    </div>
    <div v-show="open" class="action-inner stack">
      <div class="row wrap">
        <button class="primary" :disabled="disabled || !chapter.zh_paragraphs" @click="run('translate')">
          <Languages />{{ chapter.has_translated ? '重新翻译本章' : '翻译本章' }}
        </button>
        <label class="check" title="让模型提名关键词，再检索其他章节中的相关段落"
          ><input type="checkbox" v-model="rag" />跨章检索 RAG</label
        >
        <select v-if="rag" class="rag-scope" aria-label="检索范围" v-model="ragScope">
          <option value="all">前后文择优</option>
          <option value="past">只查前文</option>
          <option value="future">只查后文</option>
        </select>
        <label v-if="rag" class="check" title="每个翻译或精修批次会多调用一次模型">
          <input type="checkbox" v-model="ragAsk" />模型提名关键词
        </label>
        <label class="check" title="保留面板指定的手工词条，清除本章自动提取的旧记录"
          ><input type="checkbox" v-model="rebuild" />重建本章术语<span v-if="termCount"
            >（当前 {{ termCount }} 条）</span
          ></label
        >
      </div>
      <div v-if="canRefine" class="row wrap">
        <button :aria-pressed="picking" :disabled="disabled" @click="picking = !picking">
          <ListChecks />{{ picking ? '结束选择' : '选择段落' }}
        </button>
        <button :disabled="disabled || (picking && !count)" @click="run('refine')">
          <Sparkles />{{ picking ? '精修选中 ' + count + ' 段' : '精修整章' }}
        </button>
        <button v-if="picking" :disabled="disabled || !count" @click="run('retranslate')">
          局部重译
        </button>
        <button v-if="count" class="ghost" @click="selected = new Set()">清空选择</button>
        <label class="check" title="精修时让模型先根据中文独立重译"
          ><input type="checkbox" v-model="ignoreDraft" />精修时忽略初稿</label
        >
      </div>
      <p v-else-if="!chapter.zh_paragraphs" class="quiet">请先在编辑器中添加原文。</p>
      <div v-if="needsKey" class="alert">
        尚未配置 API Key。<RouterLink class="text-link" to="/settings">打开模型设置</RouterLink>
      </div>
      <details class="prompts">
        <summary>补充提示词 <small>按作品保存</small></summary>
        <p v-if="error" class="alert">{{ error }} <button @click="fetchPrompts">重试</button></p>
        <div v-else-if="kinds.length" class="stack">
          <div class="row wrap tight">
            <button
              class="small"
              v-for="kind of kinds"
              :key="kind.id"
              :aria-pressed="snippetTab === kind.id"
              @click="snippetTab = kind.id"
            >
              {{ kind.label }}
            </button>
          </div>
          <textarea
            rows="3"
            v-model="snippets[snippetTab]"
            aria-label="补充提示词"
            :placeholder="kinds.find((k) => k.id === snippetTab)?.placeholder"
            @blur="saveCurrent"
            @keydown.ctrl.s.prevent="saveCurrent"
            @keydown.meta.s.prevent="saveCurrent"
          />
          <div class="row between">
            <small>{{
              saving
                ? '正在保存…'
                : snippets[snippetTab] === saved[snippetTab]
                  ? '已同步'
                  : '离开输入框时自动保存'
            }}</small>
            <button class="small" :disabled="saving" @click="saveCurrent"><Save />保存提示词</button>
          </div>
        </div>
      </details>
    </div>
  </section>
</template>
