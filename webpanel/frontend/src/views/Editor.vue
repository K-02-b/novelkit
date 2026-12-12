<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import {
  ArrowUpRight,
  Plus,
  Save,
  Trash2,
  Pencil,
  RefreshCw,
  Undo2,
  FileText,
  Check,
  Download,
} from '@lucide/vue'
import { workPath, request, post, remove, useLoader, refreshWorks, notify, report } from '../api'
import { bookRoute, initialChapter, chapterTitle, lastChapter, remember } from '../book'
import { finished, running, job } from '../jobs'
import LoadingState from '../components/LoadingState.vue'

const props = defineProps({ work: { type: String, required: true }, num: String })
const router = useRouter()
const route = useRoute()
const { busy, error, load } = useLoader()
const path = workPath(props.work)
const side = route.query.side === 'origin' || route.query.new === '1' ? 'origin' : 'translated'
const wasNew = route.query.new === '1'
const creating = ref(wasNew)
const meta = ref(null)
const number = ref(null)
const value = ref('')
const saved = ref('')
const revision = ref('')
const ready = ref(false)
const stale = ref(false)
const saving = ref(false)
const managing = ref(false)
const recovered = ref(null)
const recoveryError = ref(false)
const draftKey = computed(
  () => `novelkit:draft:${encodeURIComponent(props.work)}:${side}:${number.value}`,
)
const dirty = computed(() => value.value !== saved.value)
const title = computed(() => (side === 'origin' ? '原文' : '译文'))
const counts = computed(() => [value.value.length, value.value ? value.value.split('\n').length : 0])
const blocked = computed(
  () => saving.value || managing.value || (running.value && job.current?.work === props.work),
)
const duplicate = computed(() => creating.value && meta.value?.numbers.includes(number.value))
const missing = computed(() => meta.value?.['missing_' + side].includes(number.value))
const valid = computed(() => Number.isSafeInteger(number.value) && number.value >= 0)
const confirmLeave = () =>
  !dirty.value ||
  window.confirm(
    '本页还有未保存的正文。确认离开？' +
      (recoveryError.value ? '草稿未能写入浏览器。' : '本标签页会暂存草稿。'),
  )
function guard() {
  if (saving.value) {
    notify('正在保存，请稍后再切换', 'error')
    return false
  }
  return confirmLeave()
}
onBeforeRouteUpdate(guard)
onBeforeRouteLeave(guard)
function beforeExit(e) {
  if (dirty.value || saving.value) {
    e.preventDefault()
    e.returnValue = ''
  }
}
onMounted(() => window.addEventListener('beforeunload', beforeExit))
onUnmounted(() => window.removeEventListener('beforeunload', beforeExit))

function getDraft() {
  try {
    return JSON.parse(sessionStorage.getItem(draftKey.value))
  } catch {
    return null
  }
}
function clearDraft() {
  recovered.value = null
  try {
    sessionStorage.removeItem(draftKey.value)
  } catch {
    /* optional */
  }
}
function syncDraft() {
  if (!ready.value || recovered.value) return
  if (!dirty.value) {
    clearDraft()
    return
  }
  try {
    sessionStorage.setItem(
      draftKey.value,
      JSON.stringify({ text: value.value, version: revision.value }),
    )
    recoveryError.value = false
  } catch {
    recoveryError.value = true
  }
}
watch(value, syncDraft, { flush: 'sync' })
function recover() {
  const draft = recovered.value
  if (
    draft.version !== revision.value &&
    !confirm('服务器上的内容已更改。载入草稿会替换编辑框中的文字，保存前请先核对。')
  )
    return
  recovered.value = null
  value.value = draft.text
}
function receive(data) {
  ready.value = false
  stale.value = false
  number.value = data.num
  value.value = saved.value = creating.value ? '' : data.text
  revision.value = data.version
  const draft = getDraft()
  if (typeof draft?.text === 'string' && draft.text !== saved.value) recovered.value = draft
  else clearDraft()
  ready.value = true
}
const fetchText = (n, signal) => request(`${path}/text/${n}?side=${side}`, { signal })
function refresh() {
  if (ready.value && !confirmLeave()) return
  ready.value = false
  load(
    async (signal) => {
      const inventory = await request(path + '/inventory', { signal })
      const initial = initialChapter(inventory.numbers, props.num, lastChapter(props.work))
      const create = creating.value || initial === undefined
      if (create && side !== 'origin' && !signal.aborted) {
        await router.replace({ ...bookRoute(props.work, 'edit'), query: { side: 'origin', new: '1' } })
        return null
      }
      const n = create ? (number.value ?? inventory.next_number) : initial
      return { inventory, data: await fetchText(n, signal), create }
    },
    ({ inventory, data, create }) => {
      meta.value = inventory
      creating.value = create
      receive(data)
    },
  )
}
refresh()
function numberChanged(n) {
  if (dirty.value || saving.value) return
  number.value = n
  ready.value = false
  recovered.value = null
  if (valid.value && !duplicate.value) load((signal) => fetchText(n, signal), receive)
}
function go(n, which = side, create = false) {
  const target = bookRoute(props.work, 'edit', n)
  router.push({ ...target, query: { side: which, ...(create && { new: '1' }) } })
}
async function save() {
  if (
    !ready.value ||
    saving.value ||
    stale.value ||
    duplicate.value ||
    !valid.value ||
    recovered.value ||
    !dirty.value
  )
    return
  const snapshot = value.value
  const n = number.value
  if (
    !snapshot.trim() &&
    saved.value.trim() &&
    !confirm('要清空本章' + title.value + '吗？保存前会备份旧文件。')
  )
    return
  saving.value = true
  try {
    const data = await post(`${path}/text/${n}`, {
      side,
      text: snapshot,
      create: creating.value,
      version: revision.value,
    })
    revision.value = data.version
    saved.value = snapshot
    creating.value = false
    syncDraft()
    remember(props.work, n)
    notify(
      dirty.value
        ? '已保存提交时的正文，后续输入仍待保存'
        : data.backup
          ? '已保存并备份旧文件'
          : '已保存 ' + data.path,
    )
    refreshWorks()
    try {
      meta.value = await request(path + '/inventory')
    } catch (e) {
      report(e)
    }
    // Keep the live editor mounted if typing continued during the request.
    if (wasNew && !dirty.value) {
      saving.value = false
      await router.replace({ ...bookRoute(props.work, 'edit', n), query: { side } })
    }
  } catch (e) {
    if (e.status === 409) stale.value = true
    report(e)
  } finally {
    saving.value = false
  }
}
function exportDraft() {
  const url = URL.createObjectURL(new Blob([value.value], { type: 'text/plain;charset=utf-8' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `${number.value}_${side}.txt`
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 3000)
}
watch(finished, (meta) => {
  if (meta?.work === props.work && meta.chapter === number.value && meta.state === 'done') {
    if (dirty.value || saving.value || recovered.value) stale.value = true
    else refresh()
  }
})
async function rename() {
  const next = window.prompt('新作品名', props.work)?.trim()
  if (!next || next === props.work || blocked.value || dirty.value) return
  managing.value = true
  try {
    const result = await post(path + '/rename', { name: next })
    remember(result.work, lastChapter(props.work))
    remember(props.work, null)
    await refreshWorks()
    await router.replace({ ...bookRoute(result.work, 'edit', number.value), query: { side } })
    notify('已改名为 ' + result.work)
  } catch (e) {
    report(e)
  } finally {
    managing.value = false
  }
}
async function trash() {
  if (
    blocked.value ||
    dirty.value ||
    !confirm(`将《${props.work}》和所有章节移入工作区的 .trash 目录？`)
  )
    return
  managing.value = true
  try {
    const data = await remove(path)
    remember(props.work, null)
    await refreshWorks()
    await router.replace('/overview')
    notify('作品已移至 ' + data.trash_path)
  } catch (e) {
    report(e)
  } finally {
    managing.value = false
  }
}

function changeChapter(event) {
  go(Number(event.target.value))
  // Route guards can decline the navigation. Keep this view's chapter selected.
  event.target.value = number.value
}
</script>
<template>
  <div class="row title-row between wrap">
    <div>
      <p class="eyebrow">EDITOR</p>
      <h1>章节编辑</h1>
    </div>
    <button @click="go(null, 'origin', true)" :disabled="creating || busy || saving">
      <Plus />新建章节
    </button>
  </div>
  <LoadingState v-if="!meta" :error="error" @retry="refresh" />
  <template v-else>
    <section class="card section stack">
      <div class="row wrap between">
        <div class="row wrap">
          <label v-if="creating" class="row"
            >新章号<input
              type="number"
              class="numeric"
              :value="number"
              min="0"
              step="1"
              aria-label="新章号"
              :disabled="dirty || saving"
              @change="numberChanged($event.target.valueAsNumber)"
          /></label>
          <select
            v-else
            :value="number"
            :disabled="saving"
            aria-label="选择章节"
            @change="changeChapter"
          >
            <option v-for="n in meta.numbers" :value="n" :key="n">
              {{ chapterTitle(n)
              }}{{
                meta.missing_origin.includes(n)
                  ? ' · 缺原文'
                  : meta.missing_translated.includes(n)
                    ? ' · 缺译文'
                    : ''
              }}
            </option>
          </select>
          <div class="segments">
            <button
              v-for="(label, id) in { origin: '原文', translated: '译文' }"
              :key="id"
              :aria-pressed="id === side"
              :disabled="saving || creating"
              @click="go(number, id)"
            >
              {{ label }}
            </button>
          </div>
          <button
            v-if="creating && meta.numbers.length"
            class="ghost"
            @click="go(meta.numbers[0], 'origin')"
          >
            取消新建
          </button>
        </div>
        <RouterLink v-if="!creating" class="text-link" :to="bookRoute(work, 'reader', number)"
          >中英对照<ArrowUpRight
        /></RouterLink>
      </div>
      <p v-if="duplicate || !valid" class="alert" role="alert">
        {{ duplicate ? '该章号已存在，请选择其他编号。' : '请输入非负整数，0 表示简介。' }}
      </p>
      <LoadingState v-else-if="!ready" :error="error" @retry="refresh" />
      <template v-else>
        <div v-if="stale" class="alert row wrap" role="alert">
          服务器文件已有变动，已暂停保存。可先下载草稿，再载入最新内容。
          <button @click="exportDraft"><Download />下载草稿</button>
          <button @click="refresh"><RefreshCw />重新载入</button>
        </div>
        <div v-if="recovered" class="alert row wrap" role="status">
          检测到本标签页的未保存草稿。{{ recovered.version !== revision ? '服务器内容已有变化。' : '' }}
          <button @click="recover"><Undo2 />恢复草稿</button
          ><button @click="clearDraft">丢弃草稿</button>
        </div>
        <div class="row wrap between muted">
          <span class="row tight"
            ><FileText />{{ number }}_{{ side }}.txt
            <small v-if="creating || missing">保存后创建</small></span
          >
          <span>{{ counts[0].toLocaleString() }} 字符 · {{ counts[1] }} 行</span>
        </div>
        <textarea
          class="editor"
          :aria-label="title + '正文'"
          :readonly="!!recovered"
          v-model="value"
          :placeholder="'在此输入或粘贴' + title"
          @keydown.ctrl.s.prevent="save"
          @keydown.meta.s.prevent="save"
        />
        <div class="row between wrap">
          <span class="row tight muted" :class="{ warn: dirty }"
            ><Check v-if="!dirty" />{{ dirty ? '有未保存的更改' : '未修改'
            }}{{ recoveryError ? ' · 无法在本标签页暂存草稿' : '' }}</span
          >
          <div class="row wrap">
            <small>Ctrl / ⌘ + S</small
            ><button class="primary" @click="save" :disabled="saving || !dirty || stale || !!recovered">
              <Save />{{ saving ? '保存中…' : '保存' + title }}
            </button>
          </div>
        </div>
      </template>
    </section>
    <details class="card section">
      <summary>作品管理</summary>
      <p class="muted">改名会移动作品目录。移入回收站后，可从工作区 .trash 目录手动恢复。</p>
      <div class="row wrap">
        <button :disabled="blocked || dirty" @click="rename"><Pencil />重命名作品</button>
        <button :disabled="blocked || dirty" class="danger" @click="trash"><Trash2 />移至回收站</button>
      </div>
    </details>
  </template>
</template>
