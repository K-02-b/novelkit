<script setup>
import { ref, computed, shallowRef, onBeforeUnmount } from 'vue'
import { onBeforeRouteLeave, useRouter } from 'vue-router'
import { UploadCloud, FileText, Check, ChevronDown, RotateCcw } from '@lucide/vue'
import { notify, remove, post, refreshWorks } from '../api'
import { suggestedSelection, bookRoute } from '../book'
import LoadingState from '../components/LoadingState.vue'
const router = useRouter()
const scan = shallowRef(null)
const uploading = ref(false)
const committing = ref(false)
const dragging = ref(false)
const error = ref('')
const work = ref('')
const intro = ref(null)
const start = ref(1)
const overwrite = ref(false)
const picked = ref(new Set())
const preview = ref(null)
const selected = computed(() => [...picked.value].filter((i) => i !== intro.value))
const eligible = computed(() => scan.value?.items.filter((i) => !i.empty) || [])
let disposed = false
function discard(id) {
  if (id) remove('/api/import/epub/' + id, {}, { keepalive: true }).catch(() => {})
}
function reset() {
  discard(scan.value?.scan_id)
  scan.value = null
  error.value = ''
  preview.value = null
  overwrite.value = false
  start.value = 1
}
onBeforeRouteLeave(() => !committing.value)
onBeforeUnmount(() => {
  disposed = true
  discard(scan.value?.scan_id)
})
function read(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(new Error('读取文件失败，请重新选择'))
    reader.readAsDataURL(file)
  })
}
function choose(mode) {
  if (mode === 'suggested') {
    intro.value = scan.value.suggested_intro
    picked.value = new Set(suggestedSelection(scan.value))
  } else if (mode === 'none') picked.value = new Set()
  else
    picked.value = new Set(
      eligible.value.filter((i) => mode === 'all' || (!i.extra && !i.toc)).map((i) => i.index),
    )
}
async function upload(file) {
  dragging.value = false
  if (!file || uploading.value) return
  if (!file.name.toLowerCase().endsWith('.epub')) {
    error.value = '请选择 .epub 格式的文件'
    return
  }
  if (file.size > 71 * 1024 * 1024) {
    error.value = '文件超过上传上限（71 MiB），请使用命令行拆分'
    return
  }
  error.value = ''
  uploading.value = true
  try {
    const data = await read(file)
    if (disposed) return
    const result = await post('/api/import/epub/scan', { filename: file.name, data })
    if (disposed) {
      discard(result.scan_id)
      return
    }
    scan.value = result
    work.value = file.name
      .replace(/\.epub$/i, '')
      .replace(/[\\/:*?"<>|\x00-\x1f]/g, '_')
      .trim()
      .replace(/^\.+/, '')
      .slice(0, 64)
    choose('suggested')
  } catch (e) {
    error.value = e.message
  } finally {
    uploading.value = false
  }
}
async function submit() {
  if (committing.value || !selected.value.length) return
  if (
    overwrite.value &&
    !confirm(`确认覆盖《${work.value}》中的同名原文？已存在的译文仍会保留，请在导入后核对。`)
  )
    return
  committing.value = true
  error.value = ''
  try {
    const result = await post('/api/import/epub/commit', {
      work: work.value,
      scan_id: scan.value.scan_id,
      include_intro: intro.value !== null,
      intro_index: intro.value,
      start_number: start.value,
      overwrite: overwrite.value,
      body_indices: selected.value,
    })
    scan.value = null
    notify(`已导入 ${result.count} 个文件到《${result.work}》`)
    if (result.missing_chapters.length)
      notify('原书章号可能有缺漏，请核对第 ' + result.missing_chapters.join('、') + ' 章', 'error')
    await refreshWorks()
    committing.value = false
    await router.push(bookRoute(result.work, 'reader', result.planned[0].number))
  } catch (e) {
    error.value = e.message
  } finally {
    committing.value = false
  }
}

function fileChanged(event) {
  upload(event.target.files[0])
  event.target.value = ''
}
</script>
<template>
  <div class="title-row">
    <p class="eyebrow">IMPORT</p>
    <h1>导入 EPUB</h1>
  </div>
  <p class="intro">
    选择文件后会上传到当前面板服务器进行解析。确认导入后才会写入作品目录。请只处理自己拥有版权或已获授权的文件。
  </p>
  <LoadingState v-if="uploading" message="正在上传并解析章节…" />
  <div v-else-if="!scan" class="card section">
    <input
      hidden
      ref="fileInput"
      type="file"
      accept=".epub,application/epub+zip"
      aria-label="选择 EPUB 文件"
      @change="fileChanged"
    />
    <button
      class="drop-area"
      :class="{ dragging }"
      @click="$refs.fileInput.click()"
      @dragover.prevent="dragging = true"
      @dragleave="dragging = false"
      @drop.prevent="upload($event.dataTransfer.files[0])"
    >
      <UploadCloud :size="40" /><strong>点击选择或拖入 EPUB 文件</strong><span>单个文件最多 71 MiB</span>
    </button>
    <p class="alert" v-if="error" role="alert">{{ error }}</p>
  </div>
  <form v-else @submit.prevent="submit">
    <fieldset :disabled="committing" class="stack">
      <section class="card section stack">
        <div class="row wrap between">
          <h2 class="row"><FileText />{{ scan.filename }}</h2>
          <button type="button" @click="reset"><RotateCcw />重新选择</button>
        </div>
        <div class="row wrap import-fields">
          <label class="flex">作品名称<input required v-model.trim="work" maxlength="64" /></label>
          <label class="flex"
            >简介条目（第 0 章）<select v-model="intro">
              <option :value="null">不导入简介</option>
              <option v-for="item of eligible" :key="item.index" :value="item.index">
                {{ item.title }}
              </option>
            </select></label
          >
          <label
            >正文起始章号<input
              type="number"
              v-model.number="start"
              :min="intro === null ? 0 : 1"
              required
              step="1"
              class="numeric"
          /></label>
        </div>
        <label class="check"><input type="checkbox" v-model="overwrite" />备份后覆盖同名原文</label>
      </section>
      <section class="card section stack">
        <div class="row wrap between">
          <h2>
            章节预览 <small>{{ scan.document_count }} 个条目</small>
          </h2>
          <div class="row tight wrap">
            <button type="button" class="small" @click="choose('suggested')">恢复推荐</button>
            <button type="button" class="small" @click="choose('body')">阅读顺序内正文</button>
            <button type="button" class="small" @click="choose('all')">全选非空</button>
            <button type="button" class="small" @click="choose('none')">清空</button>
          </div>
        </div>
        <p class="muted">
          按书内阅读顺序连续编号。默认跳过目录、空白页和阅读顺序之外的附加文件。点击标题可展开预览。
        </p>
        <div class="scan-list">
          <div v-for="item of scan.items" :key="item.index" class="scan-row">
            <div class="row">
              <input
                type="checkbox"
                :aria-label="'选择正文 ' + item.title"
                :value="item.index"
                v-model="picked"
                v-if="intro !== item.index"
                :disabled="item.empty"
              />
              <span v-else class="badge positive">简介</span>
              <button
                type="button"
                class="ghost flex"
                :aria-expanded="preview === item.index"
                @click="preview = preview === item.index ? null : item.index"
              >
                <span class="flex truncate">{{ item.title }}</span>
                <small v-if="item.empty">空白</small><small v-else-if="item.toc">目录</small
                ><small v-else-if="item.extra">附加</small>
                <small>{{ item.chars.toLocaleString() }} 字符</small>
                <ChevronDown :class="{ flip: preview === item.index }" />
              </button>
            </div>
            <div v-if="preview === item.index" class="excerpt">
              <small>{{ item.name }} · {{ item.paragraphs }} 段</small>
              <p>{{ item.preview || '本条为空' }}</p>
            </div>
          </div>
        </div>
        <p class="alert" v-if="error" role="alert">{{ error }}</p>
        <div class="row wrap between">
          <span class="muted"
            >已选正文 {{ selected.length }} 章{{ intro !== null ? '，另含简介' : '' }}</span
          >
          <button class="primary" :disabled="!selected.length || !work || committing">
            <Check />{{ committing ? '正在导入…' : '确认导入' }}
          </button>
        </div>
      </section>
    </fieldset>
  </form>
</template>
