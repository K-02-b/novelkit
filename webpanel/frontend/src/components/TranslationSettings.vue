<script>
import { ref } from 'vue'

// The reader and book settings are separate routes. Carry an explicit request
// to enable the new index across navigation, scoped to this tab and job.
const activateIndex = ref('')
</script>

<script setup>
import { computed, reactive, watchEffect, onScopeDispose } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { Save } from '@lucide/vue'
import { report, request, workPath, post, usePreference, useLoader, workspace } from '../api'
import { running, startJob, job, finished } from '../jobs'
import { taskLabels } from '../taskModels'

const props = defineProps({ work: String, vectors: Object, disabled: Boolean, standalone: Boolean })
const emit = defineEmits(['close'])
const memoryEnabled = defineModel('memoryEnabled', { type: Boolean, required: true })
let disposed = false
onScopeDispose(() => {
  disposed = true
})

const scopeNames = { all: '前后文择优', past: '只查前文', future: '只查后文' }
const rag = usePreference('rag', true, { syncTabs: true })
const ragScope = usePreference('ragScope', 'all', { choices: Object.keys(scopeNames), syncTabs: true })
const ragAsk = usePreference('ragAsk', true, { syncTabs: true })
const semantic = usePreference('semantic.' + props.work, false, { syncTabs: true })

const hint = computed(() => (rag.value ? scopeNames[ragScope.value] : '检索已关'))
const retrieval = computed(() => ({
  rag: rag.value,
  rag_scope: ragScope.value,
  rag_ask: ragAsk.value,
  no_memory: !memoryEnabled.value,
  semantic: !!(rag.value && semantic.value && props.vectors?.ready && props.vectors?.indexed),
}))
const indexing = computed(
  () => running.value && job.current?.kind === 'index-book' && job.current.work === props.work,
)
const empty = computed(() => workspace.works.find((book) => book.name === props.work)?.chapters === 0)
async function buildIndex() {
  if (props.disabled || running.value || empty.value || !(await flush())) return
  const enable = !props.vectors?.indexed
  emit('close')
  try {
    if (await startJob(props.work, 'index-book', {})) {
      if (enable) activateIndex.value = job.current?.id
    }
  } catch (e) {
    report(e)
  }
}
watchEffect(() => {
  const meta = finished.value
  if (meta?.kind === 'index-book' && meta.id === activateIndex.value && meta.work === props.work) {
    if (meta.state === 'done') semantic.value = true
    activateIndex.value = ''
  }
})

const path = workPath(props.work, '/snippets')
const { error, load } = useLoader()
const kinds = ref([])
const snippets = reactive({})
const saved = reactive({})
const snippetTab = ref('translate')
const saving = ref(false)
const promptFailure = ref('')
const closing = ref(false)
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
        promptFailure.value = ''
      } finally {
        saving.value = false
      }
    })
  return queue
}
function saveCurrent() {
  savePrompt(snippetTab.value).catch((e) => {
    promptFailure.value = e.message
  })
}
async function flush() {
  if (closing.value) return false
  closing.value = true
  try {
    for (const { id } of kinds.value) {
      if (snippets[id] !== saved[id]) snippetTab.value = id
      await savePrompt(id)
    }
    promptFailure.value = ''
    return !disposed
  } catch (e) {
    promptFailure.value = e.message
    return false
  } finally {
    closing.value = false
  }
}
function discardPrompt() {
  if (!confirm('放弃未能保存的补充提示词吗？')) return
  Object.assign(snippets, saved)
  promptFailure.value = ''
  emit('close')
}

function selectTab(kind) {
  snippetTab.value = kind
}
const dirty = computed(() => saving.value || kinds.value.some(({ id }) => snippets[id] !== saved[id]))
function canLeave() {
  return !dirty.value || flush()
}
onBeforeRouteLeave(canLeave)
onBeforeRouteUpdate(canLeave)
watchEffect((cleanup) => {
  if (!dirty.value) return
  function beforeExit(event) {
    event.preventDefault()
    event.returnValue = ''
  }
  window.addEventListener('beforeunload', beforeExit)
  cleanup(() => window.removeEventListener('beforeunload', beforeExit))
})
defineExpose({ hint, retrieval, savePrompt, selectTab, flush })
</script>

<template>
  <div class="stack tight">
    <div>
      <label class="check"
        ><input type="checkbox" v-model="memoryEnabled" />使用本书记忆卡与已校译例</label
      >
      <p class="quiet">
        同时控制剧情记忆、翻译偏好和规划指令。按作品保存在当前浏览器。关闭后仍使用已审定的术语译名，并在本地按规划限制后文引用。
      </p>
    </div>
    <label class="check"><input type="checkbox" v-model="rag" />跨章检索 RAG</label>
    <p class="quiet">检索开关、范围和关键词提名适用于当前浏览器里的所有作品。</p>
    <template v-if="rag">
      <select aria-label="检索范围" v-model="ragScope">
        <option v-for="(label, id) of scopeNames" :key="id" :value="id">{{ label }}</option>
      </select>
      <label class="check"><input type="checkbox" v-model="ragAsk" />模型提名关键词</label>
      <p class="quiet">提名关键词会额外调用模型。</p>
      <small v-if="empty">添加原文后可建立本地向量索引。</small>
      <div v-else-if="vectors?.ready" class="stack tight">
        <label class="check" v-if="vectors.indexed"
          ><input type="checkbox" v-model="semantic" />用本地向量补查近义段落</label
        >
        <div>
          <button class="small" :disabled="disabled || running || closing" @click="buildIndex">
            {{
              indexing
                ? '正在建立索引…'
                : vectors.indexed
                  ? '更新本地向量索引'
                  : '建立并启用本地向量索引'
            }}
          </button>
        </div>
        <p class="quiet">
          向量检索仅对本书生效。原文在本机建索引，改动后需更新。命中片段会随翻译请求发送。
        </p>
      </div>
      <details v-else-if="vectors" class="embedding-guide">
        <summary>可选的本地语义检索</summary>
        <p class="quiet">
          需要补查近义表达时，在面板所在电脑进入项目目录，激活面板的 Python
          环境，依次执行以下命令。常规检索无需安装。
        </p>
        <pre>
python -m pip install -r requirements-semantic.txt
python scripts/index_book.py --fetch-model</pre>
        <p class="quiet">
          第二条命令会从 Hugging Face 下载约 24 MB 的模型并校验，不发送书稿。重启面板并刷新后可建立索引。
        </p>
      </details>
    </template>
  </div>
  <slot />
  <details class="prompts" :open="standalone">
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
          {{ taskLabels[kind.id] || kind.label }}
        </button>
      </div>
      <textarea
        rows="3"
        v-model="snippets[snippetTab]"
        :readonly="closing"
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
  <div class="alert" v-if="promptFailure" role="alert">
    补充提示词未保存。{{ promptFailure }} 可重试或先复制内容。
    <button class="small" :disabled="closing || saving" @click="discardPrompt">放弃修改</button>
  </div>
</template>
