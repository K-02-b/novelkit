<script setup>
import { ref, reactive, computed, watch, onScopeDispose, onMounted } from 'vue'
import {
  NotebookPen,
  BookOpenCheck,
  RefreshCw,
  Sparkles,
  Languages,
  ListChecks,
  Trash2,
  Plus,
  PencilLine,
  Save,
  X,
  SlidersHorizontal,
  Ellipsis,
  BookPlus,
  LoaderCircle,
  Bell,
  LocateFixed,
  Check,
} from '@lucide/vue'
import { useRouter } from 'vue-router'
import { report, request, workPath, post, usePreference, useLoader } from '../api'
import { running, startJob, job, finished } from '../jobs'
import { bookRoute, glossaryRows, chapterTitle } from '../book'
import StyleLink from './StyleLink.vue'
import ModelDialog from './ModelDialog.vue'
import TranslationAction from './TranslationAction.vue'
import TranslationModelPicker from './TranslationModelPicker.vue'
import { useTranslationModels } from '../useTranslationModels'
import { taskGroups, translationTarget } from '../taskModels'
const router = useRouter()
const props = defineProps({ work: String, chapter: Object, disabled: Boolean })
const emit = defineEmits(['add', 'delete', 'edit', 'locate', 'refresh', 'tools', 'remember'])
const selected = defineModel('selected', { type: Set, required: true })
const picking = defineModel('picking', { type: Boolean, required: true })
const memoryEnabled = defineModel('memoryEnabled', { type: Boolean, required: true })
const options = ref(null)
const more = ref(null)
const model = ref(null)
const picker = ref(null)
const { choices, selectModel } = useTranslationModels(props.work)
function choose(kind) {
  picker.value.open(kind)
}
const actions = ref(null)
const outside = ref(false)
const scopeNames = { all: '前后文择优', past: '只查前文', future: '只查后文' }
const rag = usePreference('rag', true)
const ragScope = usePreference('ragScope', 'all', { choices: Object.keys(scopeNames) })
const ragAsk = usePreference('ragAsk', true)
const semantic = usePreference('semantic.' + props.work, false, { syncTabs: true })
const vectors = computed(() => props.chapter.insights?.semantic)
let activateIndex = ''
async function buildIndex() {
  if (disabled.value || !(await closeOptions())) return
  try {
    if (await startJob(props.work, 'index-book', {})) {
      if (!vectors.value?.indexed) activateIndex = job.current?.id
    }
  } catch (e) {
    report(e)
  }
}
const autoRefine = ref(false)
const observe = ref(false)
const hints = computed(() => props.chapter.insights?.issues.length || 0)
const ignoreDraft = ref(false)
const rebuild = ref(false)
const pending = ref(false)
const activeJob = computed(
  () => job.current?.work === props.work && job.current.chapter === props.chapter.num,
)
let observer
function key(e) {
  if (
    picking.value &&
    e.key === 'Escape' &&
    !e.defaultPrevented &&
    !e.isComposing &&
    !document.querySelector('dialog[open], .tooltip, .sidebar.open') &&
    !e.target.matches('input:not([type=checkbox]), textarea, select')
  )
    picking.value = false
}
onMounted(() => {
  observer = new IntersectionObserver(([entry]) => {
    outside.value = entry.boundingClientRect.bottom <= 0
  })
  observer.observe(actions.value)
  window.addEventListener('keydown', key)
})
let disposed = false
onScopeDispose(() => {
  disposed = true
  observer?.disconnect()
  window.removeEventListener('keydown', key)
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
async function closeOptions() {
  if (closing.value) return false
  closing.value = true
  try {
    for (const { id } of kinds.value) {
      if (snippets[id] !== saved[id]) snippetTab.value = id
      await savePrompt(id)
    }
    promptFailure.value = ''
    options.value?.close()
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
  options.value.close()
}
async function changeStyle() {
  if (await closeOptions())
    router.push({ name: 'styles', query: { work: props.work, chapter: props.chapter.num } })
}
function showOptions() {
  more.value.close()
  snippetTab.value = canRefine.value ? 'refine' : 'translate'
  options.value.showModal()
}
function manage(action) {
  more.value.close()
  emit(action)
}
function reset() {
  selected.value = new Set()
  picking.value = false
  ignoreDraft.value = false
  rebuild.value = false
  autoRefine.value = false
  observe.value = false
}
watch(() => props.chapter.version, reset)
watch(finished, (meta) => {
  if (meta.kind === 'index-book' && meta.id === activateIndex && meta.work === props.work) {
    if (meta.state === 'done') semantic.value = true
    activateIndex = ''
  }
  if (meta.work === props.work && meta.chapter === props.chapter.num && meta.state === 'done') reset()
})
watch(picking, (enabled) => {
  if (!enabled) selected.value = new Set()
})

async function run(kind) {
  if (disabled.value) return
  const { num, version, has_translated } = props.chapter
  const translating = kind === 'translate'
  const rows = [...selected.value].sort((a, b) => a - b)
  const choice = choices[kind]
  const pickingAtClick = picking.value
  const isCurrent = () => {
    if (disposed) return false
    if (choice !== choices[kind]) throw new Error('本书的模型选择已更改，请核对后重新提交。')
    return (
      props.chapter.version === version &&
      picking.value === pickingAtClick &&
      rows.length === selected.value.size &&
      rows.every((row) => selected.value.has(row))
    )
  }
  if (kind === 'retranslate' && !rows.length) return
  if (picking.value && (translating || !rows.length)) return
  if (more.value.open) more.value.close()
  pending.value = true
  try {
    const status = await request('/api/settings/credentials')
    if (!isCurrent()) return
    if (!choice && !(await model.value.ensure(status))) return
    const target = translationTarget(taskGroups(status), status.active_id, choice, kind)
    if (target.error) {
      choose(kind)
      return
    }
    const scope = rows.length ? `选中的 ${rows.length} 段` : '整章'
    if (translating && (has_translated || rebuild.value || observe.value)) {
      if (
        !confirm(
          `确定使用 ${target.label} 翻译整章？` +
            (has_translated ? '将备份并替换现有译文。' : '') +
            (rebuild.value ? '会重建本章自动生成的术语。' : '') +
            (observe.value
              ? '成功后会另发本章中文原文给当前模型提取剧情记忆草稿。模型可按需查阅前文记忆、待审线索和引句，可能产生额外费用。'
              : ''),
        )
      )
        return
    } else if (
      !translating &&
      !confirm(
        `确定使用 ${target.label} ${kind === 'refine' ? '精修' : '重译'}${scope}？将先备份原译文。`,
      )
    )
      return
    await savePrompt(kind)
    if (!isCurrent()) return
    const body = {
      profile_version: status.version,
      ...choice,
      chapter: num,
      version,
      rag: rag.value,
      rag_scope: ragScope.value,
      rag_ask: ragAsk.value,
      no_memory: !memoryEnabled.value,
      semantic: !!(rag.value && semantic.value && vectors.value?.ready && vectors.value?.indexed),
    }
    if (translating)
      Object.assign(body, {
        force: has_translated,
        rebuild_glossary: rebuild.value,
        auto_refine: autoRefine.value,
        observe: observe.value,
      })
    else Object.assign(body, { rows, ignore_draft: kind === 'refine' && ignoreDraft.value })
    await startJob(props.work, kind, body)
  } catch (e) {
    report(e)
  } finally {
    pending.value = false
  }
}
</script>
<template>
  <section ref="actions" class="card actions" aria-label="本章操作">
    <div class="row wrap between action-line">
      <div class="row tight action-main">
        <template v-if="canRefine">
          <button
            :class="{ primary: !picking }"
            :aria-pressed="picking"
            :disabled="disabled"
            @click="picking = !picking"
          >
            <ListChecks />{{ picking ? '退出选择' : '选择段落' }}
          </button>
          <TranslationAction
            v-if="!picking"
            kind="refine"
            :choice="choices.refine"
            :disabled="disabled"
            @choose="choose"
            @run="run"
          >
            <Sparkles />精修整章
          </TranslationAction>
          <small v-else>勾选左侧行号进行校稿</small>
        </template>
        <TranslationAction
          v-else-if="chapter.zh_paragraphs"
          primary
          kind="translate"
          :choice="choices.translate"
          :disabled="disabled"
          @choose="choose"
          @run="run"
        >
          <Languages />翻译本章
        </TranslationAction>
        <RouterLink
          v-else
          class="button primary"
          :to="{ ...bookRoute(work, 'edit', chapter.num), query: { side: 'origin' } }"
        >
          <PencilLine />补充原文
        </RouterLink>
      </div>
      <div class="row tight action-options">
        <button
          class="small ghost continuity-link"
          aria-label="记忆与校对"
          aria-haspopup="dialog"
          :title="
            '本章命中 ' +
            (chapter.insights?.cards || 0) +
            ' 张卡片和 ' +
            (chapter.insights?.examples || 0) +
            ' 条已校译例和 ' +
            (chapter.insights?.facts || 0) +
            ' 条剧情记忆'
          "
          @click="$emit('tools', hints || chapter.insights?.pending.length ? 'review' : 'memory')"
        >
          <BookOpenCheck />记忆与校对<span v-if="hints" class="warn">{{ hints }}</span>
        </button>
        <StyleLink :work="work" :chapter="chapter" />
        <button class="small ghost" aria-label="翻译选项" aria-haspopup="dialog" @click="showOptions">
          <SlidersHorizontal />翻译选项<span class="option-hint">{{
            rag ? scopeNames[ragScope] : '检索已关'
          }}</span>
        </button>
        <button
          class="icon ghost"
          aria-label="更多操作"
          title="更多操作"
          aria-haspopup="dialog"
          @click="more.showModal()"
        >
          <Ellipsis />
        </button>
      </div>
    </div>
    <p class="quiet action-hint" v-if="ignoreDraft || rebuild || autoRefine || observe">
      {{
        [
          ignoreDraft && '精修时忽略初稿',
          rebuild && '整章翻译时重建术语',
          autoRefine && '整章翻译后自动审校',
          observe && '翻译后提取剧情记忆',
        ]
          .filter(Boolean)
          .join(' · ')
      }}
    </p>
    <dialog ref="more" aria-labelledby="more-title">
      <div class="section stack">
        <div class="row between">
          <h2 id="more-title">{{ chapterTitle(chapter.num) }} · 更多操作</h2>
          <button class="ghost icon" aria-label="关闭更多操作" @click="more.close()"><X /></button>
        </div>
        <div class="stack tight more-list">
          <RouterLink class="button" :to="bookRoute(work, 'edit', chapter.num)"
            ><PencilLine />编辑本章</RouterLink
          >
          <button @click="manage('add')"><Plus />指定术语</button>
          <button class="reload-small" @click="manage('refresh')"><RefreshCw />刷新章节</button>
          <RouterLink
            v-if="chapter.en_words"
            class="button"
            :to="{ name: 'styles', query: { work, chapter: chapter.num, collect: '1' } }"
          >
            <BookPlus />将本章译文加入参考库
          </RouterLink>
        </div>
        <div class="stack tight more-list" v-if="!picking">
          <small>以下操作会先备份章节文件，并要求确认。</small>
          <TranslationAction
            v-if="canRefine"
            kind="translate"
            :choice="choices.translate"
            :disabled="disabled"
            @choose="choose"
            @run="run"
          >
            <Languages />重新翻译本章
          </TranslationAction>
          <button class="danger ghost" :disabled="disabled" @click="manage('delete')">
            <Trash2 />删除本章
          </button>
        </div>
        <small v-else>退出段落选择后，才能重新翻译或删除整章。</small>
      </div>
    </dialog>

    <dialog ref="options" aria-labelledby="options-title" @cancel.prevent="closeOptions">
      <div class="stack section">
        <div class="row between">
          <h2 class="row tight" id="options-title"><SlidersHorizontal />翻译选项</h2>
          <button class="ghost icon" aria-label="关闭翻译选项" @click="closeOptions"><X /></button>
        </div>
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
          <template v-if="rag">
            <select aria-label="检索范围" v-model="ragScope">
              <option v-for="(label, id) of scopeNames" :key="id" :value="id">{{ label }}</option>
            </select>
            <label class="check"><input type="checkbox" v-model="ragAsk" />模型提名关键词</label>
            <p class="quiet">提名关键词会额外调用模型。检索偏好在此浏览器中保留。</p>
            <div v-if="vectors?.ready" class="stack tight">
              <label class="check" v-if="vectors.indexed"
                ><input type="checkbox" v-model="semantic" />用本地向量补查近义段落</label
              >
              <div>
                <button class="small" :disabled="disabled" @click="buildIndex">
                  {{ vectors.indexed ? '更新本地向量索引' : '建立并启用本地向量索引' }}
                </button>
              </div>
              <p class="quiet">
                仅在本机处理中文原文。新增或改过的章节需更新索引。检索到的原文会随翻译请求发送。
              </p>
            </div>
            <details v-else class="embedding-guide">
              <summary>可选的本地语义检索</summary>
              <p class="quiet">
                需要补查近义表达时，在面板所在电脑进入项目目录，激活面板的 Python
                环境，依次执行以下命令。常规检索无需安装。
              </p>
              <pre>
python -m pip install -r requirements-semantic.txt
python scripts/index_book.py --fetch-model</pre>
              <p class="quiet">
                第二条命令会从 Hugging Face 下载约 24 MB
                的模型并校验，不发送书稿。重启面板并刷新后可建立索引。
              </p>
            </details>
          </template>
        </div>
        <div class="stack tight">
          <strong>仅本章</strong>
          <label class="check"
            ><input type="checkbox" v-model="observe" />整章翻译后自动提取剧情记忆</label
          >
          <p class="quiet">
            成功后另发本章中文原文给模型，可能产生额外费用。请到「记忆与校对 → 剧情记忆」审核草稿。
          </p>
          <label class="check"><input type="checkbox" v-model="autoRefine" />整章翻译后自动审校</label>
          <p class="quiet">请模型核对原文、人物口吻与初稿，按需重译。额外调用模型 1 至 2 次。</p>
          <label v-if="canRefine" class="check"
            ><input type="checkbox" v-model="ignoreDraft" />精修时忽略初稿</label
          >
          <label class="check"
            ><input type="checkbox" v-model="rebuild" />重建本章术语<span v-if="termCount"
              >（当前 {{ termCount }} 条）</span
            ></label
          >
          <p class="quiet">重建仅在整章翻译时生效，会保留手工指定的词条。</p>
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
        <div class="row wrap between">
          <button class="small ghost" @click="changeStyle"><NotebookPen />配置文风参考</button>
          <button class="primary" @click="closeOptions"><Check />完成</button>
        </div>
      </div>
    </dialog>
    <ModelDialog ref="model" />
    <TranslationModelPicker ref="picker" :choices="choices" @select="selectModel" />

    <div
      role="group"
      aria-label="任务进度"
      v-if="activeJob && running && outside"
      class="reader-dock row tight"
    >
      <LoaderCircle class="spin accent" /><span role="status" class="truncate"
        >正在处理{{ chapterTitle(chapter.num) }}…</span
      >
      <button class="small" aria-haspopup="dialog" @click="job.open = true"><Bell />查看进度</button>
    </div>
    <div role="group" v-else-if="picking" class="reader-dock pick-tools row wrap" aria-label="段落校稿">
      <div class="row tight pick-meta">
        <strong role="status">{{ count ? '已选 ' + count + ' 段' : '点击行号选段' }}</strong>
        <button
          v-if="count"
          class="small ghost"
          aria-label="定位已选段落"
          title="定位已选段落"
          @click="$emit('locate')"
        >
          <LocateFixed />定位
        </button>
        <button v-if="count" class="small ghost" :disabled="disabled" @click="$emit('remember')">
          存为译例
        </button>
        <button v-if="count" class="small ghost" aria-label="清空选择" @click="selected = new Set()">
          清空
        </button>
        <button class="icon ghost" aria-label="设置校稿选项" title="翻译选项" @click="showOptions">
          <SlidersHorizontal />
        </button>
        <button
          class="icon ghost"
          aria-label="退出段落选择"
          title="退出选择 (Esc)"
          @click="picking = false"
        >
          <X />
        </button>
      </div>
      <div v-if="count" class="row tight pick-actions">
        <button v-if="count === 1" :disabled="disabled" @click="$emit('edit', [...selected][0])">
          <PencilLine />手改译文
        </button>
        <TranslationAction
          kind="retranslate"
          :choice="choices.retranslate"
          :disabled="disabled"
          @choose="choose"
          @run="run"
        >
          局部重译
        </TranslationAction>
        <TranslationAction
          primary
          kind="refine"
          :choice="choices.refine"
          :disabled="disabled"
          @choose="choose"
          @run="run"
        >
          <Sparkles />精修选中 {{ count }} 段
        </TranslationAction>
      </div>
    </div>
  </section>
</template>
