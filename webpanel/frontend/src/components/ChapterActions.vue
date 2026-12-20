<script setup>
import { ref, computed, watch, onScopeDispose, onMounted } from 'vue'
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
import { report, request } from '../api'
import { running, startJob, job, finished } from '../jobs'
import { bookRoute, glossaryRows, chapterTitle } from '../book'
import StyleLink from './StyleLink.vue'
import TranslationSettings from './TranslationSettings.vue'
import RefineDialog from './RefineDialog.vue'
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
const refine = ref(null)
const settings = ref(null)
const autoRefine = ref(false)
const observe = ref(false)
const hints = computed(() => props.chapter.insights?.issues.length || 0)
const ignoreDraft = ref(false)
const rebuild = ref(false)
const pending = ref(false)
const activeJob = computed(
  () => job.current?.work === props.work && job.current.chapter === props.chapter.num,
)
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
  window.addEventListener('keydown', key)
})
let disposed = false
onScopeDispose(() => {
  disposed = true
  window.removeEventListener('keydown', key)
})
const canRefine = computed(() => props.chapter.en_paragraphs > 0 && props.chapter.zh_paragraphs > 0)
const disabled = computed(() => pending.value || running.value || props.disabled)
const count = computed(() => selected.value.size)
const termCount = computed(() => glossaryRows(props.chapter.glossary, props.chapter.num).length)
async function closeOptions() {
  if (!(await settings.value.flush())) return false
  options.value.close()
  return true
}
async function changeStyle() {
  if (await closeOptions())
    router.push({ name: 'styles', query: { work: props.work, chapter: props.chapter.num } })
}
function showOptions() {
  more.value.close()
  settings.value.selectTab(canRefine.value ? 'refine' : 'translate')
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
    let feedback = ''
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
    } else if (kind === 'refine') {
      feedback = await refine.value.ask({
        chapter: num,
        count: rows.length,
        model: target.label,
        ignoreDraft: ignoreDraft.value,
      })
      if (feedback === null || !isCurrent() || running.value) return
    } else if (
      kind === 'retranslate' &&
      !confirm(`确定使用 ${target.label} 重译选中的 ${rows.length} 段？将先备份原译文。`)
    )
      return
    await settings.value.savePrompt(kind)
    if (!isCurrent()) return
    const body = {
      profile_version: status.version,
      ...choice,
      chapter: num,
      version,
      ...settings.value.retrieval,
    }
    if (translating)
      Object.assign(body, {
        force: has_translated,
        rebuild_glossary: rebuild.value,
        auto_refine: autoRefine.value,
        observe: observe.value,
      })
    else Object.assign(body, { rows, ignore_draft: kind === 'refine' && ignoreDraft.value })
    if (feedback) body.feedback = feedback
    await startJob(props.work, kind, body)
  } catch (e) {
    report(e)
  } finally {
    pending.value = false
  }
}
</script>
<template>
  <section class="card actions" aria-label="本章操作">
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
          <SlidersHorizontal />翻译选项<span class="option-hint">{{ settings?.hint }}</span>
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
        <TranslationSettings
          ref="settings"
          :work="work"
          :vectors="chapter.insights?.semantic"
          :disabled="disabled"
          v-model:memory-enabled="memoryEnabled"
          @close="options.close()"
        >
          <div class="stack tight">
            <strong>仅本章</strong>
            <label class="check"
              ><input type="checkbox" v-model="observe" />整章翻译后自动提取剧情记忆</label
            >
            <p class="quiet">
              成功后另发本章中文原文给模型，可能产生额外费用。可到「作品管理 → 审核中心」审核草稿。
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
        </TranslationSettings>
        <div class="row wrap between">
          <button class="small ghost" @click="changeStyle"><NotebookPen />配置文风参考</button>
          <button class="primary" @click="closeOptions"><Check />完成</button>
        </div>
      </div>
    </dialog>
    <ModelDialog ref="model" />
    <RefineDialog ref="refine" />
    <TranslationModelPicker ref="picker" :choices="choices" @select="selectModel" />

    <div role="group" aria-label="任务进度" v-if="activeJob && running" class="reader-dock row tight">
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
