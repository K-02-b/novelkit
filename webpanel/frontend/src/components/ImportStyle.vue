<script setup>
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import { X, BookOpen, UploadCloud, LoaderCircle } from '@lucide/vue'
import { request, post, remove, fileData, workspace, workPath } from '../api'
import { chapterTitle } from '../book'
import { splitTags } from '../styleRefs'
import StyleTags from './StyleTags.vue'
const props = defineProps({ tags: Array, source: String, sourceChapter: Number, initialMode: String })
const emit = defineEmits(['close', 'saved'])
const modal = ref(null)
const mode = ref('original')
const work = ref('')
const title = ref('')
const category = ref('')
const items = ref([])
const picked = ref(new Set())
const working = ref('')
const error = ref('')
const token = ref('')
const filename = ref('')
const search = ref('')
const matches = computed(() =>
  items.value.filter((c) => c.title.toLowerCase().includes(search.value.trim().toLowerCase())),
)
const translated = computed(() => workspace.works.filter((w) => w.translated))
let alive = true
function discard(id) {
  if (id) remove('/api/import/epub/' + id, {}, { keepalive: true }).catch(() => {})
}
function clear(next) {
  discard(token.value)
  mode.value = next
  items.value = []
  filename.value = ''
  title.value = ''
  error.value = ''
  token.value = ''
  work.value = ''
  picked.value = new Set()
  search.value = ''
}
onMounted(() => {
  modal.value.showModal()
  if (props.initialMode === 'translation') loadWork(props.source || '', props.sourceChapter)
})
onBeforeUnmount(() => {
  alive = false
  discard(token.value)
})
function fileChanged(event) {
  loadFile(event.target.files[0])
  event.target.value = ''
}
async function loadFile(file) {
  if (!file || working.value) return
  clear('original')
  if (!/\.(txt|epub)$/i.test(file.name)) {
    error.value = '请选择 .txt 或 .epub 文件'
    return
  }
  if (file.size > 24 * 1024 * 1024) {
    error.value = '请按卷拆分，单个文件最多 24 MiB'
    return
  }
  working.value = '正在识别章节…'
  try {
    const data = await fileData(file)
    if (!alive) return
    const result = await post('/api/styles/scan', { filename: file.name, data })
    if (!alive) {
      discard(result.scan_id)
      return
    }
    token.value = result.scan_id
    filename.value = file.name
    items.value = result.items
    title.value = file.name.replace(/\.(txt|epub)$/i, '').slice(0, 120)
    picked.value = new Set(result.items.filter((i) => !i.extra).map((i) => i.index))
  } catch (e) {
    error.value = e.message
  } finally {
    working.value = ''
  }
}
async function loadWork(name, number = null) {
  clear('translation')
  if (!name) return
  work.value = name
  title.value = name + ' · 已校译文'
  working.value = '正在读取章节…'
  try {
    const result = await request(workPath(name, '/chapters'))
    items.value = result.chapters
      .filter((c) => c.en_words)
      .map((c) => ({ index: c.num, title: chapterTitle(c.num), words: c.en_words }))
    if (number != null) {
      if (items.value.some((c) => c.index === number)) {
        picked.value = new Set([number])
        title.value = (name + ' · ' + chapterTitle(number) + '译文').slice(0, 120)
      } else error.value = '当前章没有可用的英文译文，请选择其他章节'
    }
    if (!items.value.length) error.value = '这部作品还没有可参考的英文译文'
  } catch (e) {
    error.value = e.message
  } finally {
    working.value = ''
  }
}
async function save() {
  if (working.value || !picked.value.size) return
  working.value = '正在加入参考库…'
  error.value = ''
  try {
    const data = await post('/api/styles', {
      title: title.value.trim(),
      tags: splitTags(category.value),
      numbers: [...picked.value],
      ...(mode.value === 'translation' ? { work: work.value } : { scan_id: token.value }),
    })
    token.value = ''
    emit('saved', data.book)
  } catch (e) {
    error.value = e.message
  } finally {
    working.value = ''
  }
}
</script>
<template>
  <dialog
    class="style-dialog"
    ref="modal"
    aria-labelledby="style-add-title"
    @cancel.prevent="!working && $emit('close')"
  >
    <form class="stack section" @submit.prevent="save">
      <div class="row between">
        <h2 id="style-add-title">加入文风参考库</h2>
        <button
          type="button"
          class="ghost icon"
          aria-label="关闭"
          :disabled="!!working"
          @click="$emit('close')"
        >
          <X />
        </button>
      </div>
      <fieldset class="stack" :disabled="!!working">
        <div class="segments">
          <button
            type="button"
            :aria-pressed="mode === 'original'"
            @click="mode !== 'original' && clear('original')"
          >
            <UploadCloud />英文小说
          </button>
          <button
            type="button"
            :aria-pressed="mode === 'translation'"
            @click="
              mode !== 'translation' &&
              loadWork(translated.some((w) => w.name === props.source) ? props.source : '')
            "
          >
            <BookOpen />已有译文
          </button>
        </div>
        <template v-if="mode === 'original'">
          <input
            ref="file"
            type="file"
            accept=".epub,.txt"
            hidden
            aria-label="英文小说文件"
            @change="fileChanged"
          />
          <button
            type="button"
            class="style-drop"
            @click="$refs.file.click()"
            @dragover.prevent
            @drop.prevent="loadFile($event.dataTransfer.files[0])"
          >
            <UploadCloud :size="26" /><span>{{ filename || '选择或拖入英文小说' }}</span>
            <small>EPUB 或 UTF-8 TXT · 最大 24 MiB</small>
          </button>
          <small>只导入有权使用的文本。文件保存在工作区，导入时不会发送给模型。</small>
        </template>
        <template v-else>
          <label
            >来源作品<select :value="work" @change="loadWork($event.target.value)">
              <option value="">选择已有译文的作品</option>
              <option v-for="w in translated" :key="w.name" :value="w.name">{{ w.name }}</option>
            </select></label
          >
          <small>{{
            translated.length
              ? '请勾选已确认文风的译文。这里保存独立副本，原作之后的编辑不会改变它。'
              : '暂时没有英文译文。翻译完成后可以在这里选章。'
          }}</small>
        </template>
        <template v-if="items.length">
          <label>参考书名<input v-model="title" maxlength="120" required /></label>
          <StyleTags v-model="category" :tags="tags" />
          <div class="stack tight">
            <div class="row between wrap tight">
              <strong>选择章节 · {{ picked.size }} / {{ items.length }}</strong>
              <div class="row tight">
                <button
                  type="button"
                  class="small"
                  @click="picked = new Set([...picked, ...matches.map((i) => i.index)])"
                >
                  全选{{ search ? '搜索结果' : '' }}
                </button>
                <button type="button" class="small" @click="picked = new Set()">清空</button>
              </div>
            </div>
            <input
              v-if="items.length > 8"
              type="search"
              v-model="search"
              placeholder="查找章节"
              aria-label="查找导入章节"
            />
            <div class="style-list">
              <label v-for="i in matches" :key="i.index" class="style-pick check">
                <input type="checkbox" v-model="picked" :value="i.index" />
                <span class="flex"
                  ><strong>{{ i.title }}</strong
                  ><small v-if="i.preview" class="style-quote truncate">{{ i.preview }}</small></span
                >
                <small>{{ i.words.toLocaleString() }} 词</small>
              </label>
              <p class="quiet" v-if="!matches.length">找不到该章节</p>
            </div>
          </div>
        </template>
      </fieldset>
      <p class="alert" role="alert" v-if="error">{{ error }}</p>
      <div class="row wrap between style-save">
        <span class="quiet" role="status" v-if="working"
          ><LoaderCircle class="spin" /> {{ working }}</span
        >
        <span v-else class="quiet"
          >{{ picked.size ? '已选 ' + picked.size + ' 章 · ' : '' }}保存后可生成 AI 文风总结</span
        >
        <button class="primary" :disabled="!!working || !picked.size || !title.trim()">
          加入参考库
        </button>
      </div>
    </form>
  </dialog>
</template>
