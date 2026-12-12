<script setup>
import { ref, computed, watch } from 'vue'
import {
  Pin,
  X,
  Save,
  BookOpen,
  Eye,
  ArrowRight,
  SlidersHorizontal,
  UploadCloud,
  Search,
} from '@lucide/vue'
import { request, workPath, workspace, post, notify, useLoader } from '../api'
import { bookRoute, chapterTitle, initialChapter, lastChapter } from '../book'
import { mergePins, splitTags, sourceName, chapterLabel, preparePolicy } from '../styleRefs'
import StyleTags from './StyleTags.vue'
import LoadingState from './LoadingState.vue'
const props = defineProps({
  targetWork: String,
  chapter: String,
  books: Array,
  tags: Array,
  initialPins: Array,
  initialGenres: Array,
  returnWork: String,
  returnChapter: String,
})
const emit = defineEmits(['dirty', 'busy', 'add', 'target', 'applied'])
const work = ref('')
const policy = ref()
const saved = ref('')
const category = ref('')
const chapters = ref([])
const number = ref(null)
const lookup = ref({})
const book = ref('')
const picked = ref(null)
const keyword = ref('')
const live = ref(null)
const returnLabel = computed(() =>
  props.returnWork === work.value && props.returnChapter
    ? '保存并返回' + chapterTitle(props.returnChapter)
    : '',
)
const saving = ref(false)
const trouble = ref('')
const preview = ref(null)
const previewBusy = ref(false)
const { load, busy, error } = useLoader()
const picker = useLoader()
const selected = computed(() => lookup.value[book.value])
const choices = computed(() => {
  const q = keyword.value.normalize('NFKC').trim().toLowerCase()
  return (selected.value?.chapters || []).filter((c) =>
    [c.title, c.num, c.scene].join(' ').toLowerCase().includes(q),
  )
})
watch(choices, (items) => {
  if (!items.some((c) => c.num === picked.value)) picked.value = items[0]?.num ?? null
})
const payload = computed(() => policy.value && { ...policy.value, tags: splitTags(category.value) })
const dirty = computed(() => !!policy.value && JSON.stringify(payload.value) !== saved.value)
const empty = computed(
  () =>
    !props.books.length &&
    !dirty.value &&
    !policy.value?.enabled &&
    !policy.value?.pins.length &&
    !policy.value?.tags.length,
)
const ready = computed(
  () =>
    !policy.value?.enabled ||
    policy.value.pins.length ||
    (policy.value.auto && payload.value.tags.length),
)
const endpoint = computed(() => workPath(work.value, '/style'))
const title = (id) => props.books.find((b) => b.id === id)?.title
watch(dirty, (v) => emit('dirty', v), { flush: 'sync' })
watch(number, (n) => {
  if (n != null) emit('target', work.value, n)
})
watch(saving, (v) => emit('busy', v), { flush: 'sync' })
watch(
  () => workspace.works,
  (list) => {
    if (!work.value && list.some((w) => w.name === props.targetWork)) selectWork(props.targetWork)
  },
  { immediate: true },
)
function selectWork(name, event) {
  if (saving.value || (dirty.value && !confirm('切换作品会放弃未保存的参考设置，确认切换吗？'))) {
    if (event) event.target.value = work.value
    return
  }
  work.value = name
  emit('target', name, props.targetWork === name ? props.chapter : null)
  policy.value = null
  number.value = null
  trouble.value = ''
  load(
    async (signal) => {
      const [settings, inventory] = await Promise.all([
        request(workPath(name, '/style'), { signal }),
        request(workPath(name, '/chapters'), { signal }),
      ])
      const prepared = preparePolicy(settings.settings, props.initialPins, props.initialGenres)
      const pins = prepared.pins
      const needed = [...new Set(pins.map((p) => p.book))].filter((id) => title(id) && !lookup.value[id])
      const extra = await Promise.all(needed.map((id) => request('/api/styles/' + id, { signal })))
      return { settings: settings.settings, inventory, extra, prepared }
    },
    ({ settings, inventory, extra, prepared }) => {
      for (const b of extra) lookup.value[b.book.id] = b.book
      chapters.value = inventory.chapters.filter((c) => c.has_origin).map((c) => c.num)
      number.value =
        initialChapter(
          chapters.value,
          props.targetWork === name ? props.chapter : null,
          lastChapter(name),
        ) ?? null
      saved.value = JSON.stringify(settings)
      category.value = prepared.tags.join('，')
      policy.value = prepared
      book.value = props.initialPins[0]?.book || props.books[0]?.id || ''
    },
  )
}
watch(book, (id) => {
  keyword.value = ''
  picked.value = null
  if (!id) return
  picker.load(
    async (signal) => lookup.value[id] || (await request('/api/styles/' + id, { signal })).book,
    (b) => {
      lookup.value[b.id] = b
      picked.value = choices.value[0]?.num ?? null
    },
  )
})
function removePin(i) {
  policy.value.pins.splice(i, 1)
  trouble.value = ''
}
function addPin() {
  if (!selected.value || picked.value == null) return
  const before = policy.value.pins
  const next = mergePins(before, [{ book: book.value, num: picked.value }])
  if (next.length === before.length) {
    notify('已经固定了这一章')
    return
  }
  policy.value.pins = next
  policy.value.enabled = true
}
const canSave = computed(
  () =>
    !saving.value &&
    ready.value &&
    policy.value?.pins.length <= 4 &&
    payload.value.tags.length <= 12 &&
    dirty.value,
)
async function save(shouldReturn = false) {
  if (!canSave.value) return
  saving.value = true
  trouble.value = ''
  try {
    const data = await post(endpoint.value, payload.value)
    category.value = data.settings.tags.join('，')
    saved.value = JSON.stringify(data.settings)
    policy.value = data.settings
    notify('《' + work.value + '》的文风参考已' + (data.settings.enabled ? '启用' : '停用'))
    saving.value = false
    emit('applied', shouldReturn)
  } catch (e) {
    trouble.value = e.message
  } finally {
    saving.value = false
  }
}
watch(
  [payload, number, work],
  ([config, n], _, cleanup) => {
    preview.value = null
    previewBusy.value = false
    if (
      !config?.enabled ||
      n == null ||
      config.pins.length > 4 ||
      config.tags.length > 12 ||
      !ready.value
    )
      return
    const controller = new AbortController()
    const { signal } = controller
    previewBusy.value = true
    const timer = setTimeout(async () => {
      try {
        const result = await request(endpoint.value + '/preview', {
          signal,
          method: 'POST',
          body: { settings: config, chapter: n },
        })
        if (!signal.aborted) preview.value = result
      } catch (e) {
        if (!signal.aborted) preview.value = { error: e.message }
      } finally {
        if (!signal.aborted) previewBusy.value = false
      }
    }, 220)
    cleanup(() => {
      clearTimeout(timer)
      controller.abort()
    })
  },
  { deep: true },
)
</script>
<template>
  <div v-if="!workspace.works.length && !work" class="card empty">
    <BookOpen />
    <p>先导入待译作品，再为它配置文风参考。</p>
    <RouterLink to="/import" class="button">导入 EPUB</RouterLink>
  </div>
  <div v-else class="style-policy stack">
    <div class="row wrap between">
      <label class="row wrap tight"
        >待译作品
        <select
          class="style-target"
          :value="work"
          :disabled="busy || saving"
          @change="selectWork($event.target.value, $event)"
        >
          <option value="" disabled>请选择待译作品</option>
          <option v-for="w in workspace.works" :key="w.name" :value="w.name">{{ w.name }}</option>
        </select>
      </label>
      <RouterLink v-if="number != null" class="text-link" :to="bookRoute(work, 'reader', number)"
        >中英对照 <ArrowRight
      /></RouterLink>
    </div>
    <section v-if="!work" class="card section stack choose-work">
      <h2>选择要应用文风的作品</h2>
      <p v-if="initialPins.length">
        准备固定《{{ title(initialPins[0].book) }}》中的 {{ initialPins.length }} 章。
      </p>
      <p v-else-if="initialGenres.length">准备带入分类 · {{ initialGenres.join(' / ') }}</p>
      <p class="muted">选择上方的待译作品后，可以预览参考结果。保存前不会修改任何作品。</p>
    </section>
    <LoadingState v-else-if="error || busy || !policy" :error="error" @retry="selectWork(work)" />
    <section v-else-if="empty" class="card section style-welcome">
      <h2>为《{{ work }}》添加第一部参考书</h2>
      <p>上传喜欢的英文小说，或选用自己已经校对过的译文。添加分类后可以自动匹配，也可以只固定几章。</p>
      <div class="row wrap">
        <button class="primary" @click="emit('add', 'original')"><UploadCloud />上传英文小说</button>
        <button @click="emit('add', 'translation')"><BookOpen />选择已有译文</button>
      </div>
      <small>文件保存在工作区。导入不会调用模型。</small>
    </section>
    <div class="style-config" v-else>
      <section class="card section stack">
        <fieldset class="stack" :disabled="saving">
          <div class="row between wrap">
            <h2 class="row tight"><SlidersHorizontal />参考设置</h2>
            <label class="check"><input type="checkbox" v-model="policy.enabled" />本书启用</label>
          </div>
          <p class="quiet" v-if="!policy.enabled">
            当前未启用。勾选「本书启用」后，分类和固定章节才会用于翻译。
          </p>
          <StyleTags v-model="category" :tags="tags" label="作品分类" />
          <label class="check"><input type="checkbox" v-model="policy.auto" />自动匹配同类参考书</label>
          <div v-if="policy.auto" class="stack tight">
            <label
              >自动匹配来源<select v-model="policy.mode">
                <option value="both">英文原作和已有译文</option>
                <option value="original">仅英文原作</option>
                <option value="translation">仅已有译文</option>
              </select></label
            >
            <small>至少一个分类相同才会入选。结合场景、对白占比匹配，最多自动选 2 章。</small>
          </div>
          <div class="stack tight style-rule">
            <div class="row between">
              <strong class="row tight"><Pin />固定章节</strong
              ><small>{{ policy.pins.length }} / 4</small>
            </div>
            <small>每次优先使用，独立于自动匹配选项。同一部书只参考已译前文。</small>
            <div v-for="(p, i) in policy.pins" :key="p.book + '/' + p.num" class="style-pinned row">
              <div class="flex">
                <strong>{{ title(p.book) || '参考书已移除' }}</strong>
                <p class="quiet">{{ chapterLabel(lookup[p.book], p.num) }}</p>
              </div>
              <button
                class="ghost icon"
                :aria-label="'取消固定 ' + chapterLabel(lookup[p.book], p.num)"
                @click="removePin(i)"
              >
                <X />
              </button>
            </div>
            <div v-if="books.length" class="stack tight">
              <select v-model="book" aria-label="选择参考书">
                <option v-for="b of books" :key="b.id" :value="b.id">
                  {{ b.title }} · {{ sourceName(b.kind) }}
                </option>
              </select>
              <label v-if="selected?.chapters.length > 8" class="search">
                <Search /><input
                  type="search"
                  aria-label="筛选固定章节"
                  v-model="keyword"
                  placeholder="查找章号、标题或场景"
                />
              </label>
              <p v-if="keyword && !choices.length" class="quiet">未找到对应章节</p>
              <div class="row tight">
                <select class="flex" aria-label="选择固定章节" v-model="picked">
                  <option v-for="c in choices" :value="c.num" :key="c.num">
                    {{ c.title }} · {{ c.scene }}
                  </option>
                </select>
                <button
                  :disabled="policy.pins.length >= 4 || picked == null || picker.busy.value"
                  @click="addPin"
                >
                  <Pin />固定
                </button>
              </div>
              <small v-if="picker.error.value" class="warn">{{ picker.error.value }}</small>
            </div>
            <button v-else @click="emit('add', 'original')">添加参考书</button>
          </div>
          <div class="stack tight style-rule">
            <label class="check"
              ><input type="checkbox" v-model="policy.excerpts" />同时向模型发送英文短片段</label
            >
            <p class="quiet">
              默认只发送统计特征和已保存的文风说明。勾选后，每个参考章额外提供最多 320
              个字符。请确保有使用权限。
            </p>
          </div>
        </fieldset>
        <p v-if="trouble" role="alert" class="alert">
          {{ trouble }}
          <button v-if="trouble.includes('刷新')" class="small" @click="selectWork(work)">
            刷新设置
          </button>
        </p>
        <p class="alert" v-if="!ready">请设置分类并开启自动匹配，或手动固定章节。</p>
        <p v-if="policy.pins.length > 4" class="alert">最多固定 4 章，请移除多余的章节。</p>
        <p v-if="payload.tags.length > 12" class="alert">最多设置 12 个分类，请删减后保存。</p>
      </section>
      <section ref="live" class="card section stack style-live">
        <h2 class="row tight"><Eye />本章匹配预览</h2>
        <label v-if="chapters.length"
          >待译章节<select v-model="number">
            <option v-for="c in chapters" :key="c" :value="c">{{ chapterTitle(c) }}</option>
          </select></label
        >
        <p v-if="!policy.enabled" class="quiet">勾选「本书启用」，查看按当前设置选出的参考章节。</p>
        <p v-else-if="!chapters.length" class="quiet">没有可供预览的原文章节。</p>
        <p class="quiet" role="status" v-else-if="previewBusy">正在匹配…</p>
        <template v-else-if="preview">
          <p v-if="preview.error" role="alert" class="alert">{{ preview.error }}</p>
          <template v-else>
            <p class="quiet">
              识别场景 · {{ preview.scene }} · 匹配 {{ preview.matches.length }} 章
              <span v-if="preview.tones?.length"> · 原文语气线索 {{ preview.tones.join('、') }}</span>
            </p>
            <p v-if="!preview.matches.length" class="alert">
              本章还没有匹配的参考。请核对分类、匹配来源及固定章节。
            </p>
            <div v-for="m in preview.matches" :key="m.book + '/' + m.num" class="style-hit stack tight">
              <div class="row tight wrap">
                <span class="positive badge">{{ m.reason }}</span><small>{{ sourceName(m.kind) }}</small>
              </div>
              <strong>{{ m.title }}</strong>
              <p class="quiet">{{ m.chapter }} · {{ m.scene }}</p>
              <small
                >统计特征{{ m.guide ? ' · 文风说明' : '' }}{{ m.excerpt ? ' · 英文片段' : ''
                }}{{ m.tones?.length ? ' · 样本线索 ' + m.tones.join('、') : '' }}</small
              >
            </div>
            <p v-for="w in preview.warnings" :key="w" class="alert">{{ w }}</p>
            <details v-if="preview.block">
              <summary>查看模型将收到的文风参考</summary>
              <p class="style-block">{{ preview.block }}</p>
            </details>
          </template>
        </template>
        <p class="quiet">预览只在本地计算，按整章匹配。局部重译和精修会根据目标段落重新选取参考。</p>
      </section>
      <div class="row wrap between style-save card policy-actions">
        <small>{{ dirty ? '修改尚未保存' : policy.enabled ? '已启用' : '本书未启用' }}</small>
        <button
          v-if="policy.enabled"
          class="preview-jump small"
          @click="live.scrollIntoView({ block: 'start' })"
        >
          查看匹配
        </button>
        <button class="primary" :disabled="!canSave" @click="save(!!returnLabel)">
          <Save />{{
            saving ? '保存中…' : returnLabel || (policy.enabled ? '保存作品设置' : '保存为停用')
          }}
        </button>
      </div>
    </div>
  </div>
</template>
