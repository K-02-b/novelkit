<script>
// Just the most recent reader in this tab. No manuscript text or selection is written to storage.
let place = null
</script>
<script setup>
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import {
  ChevronLeft,
  ChevronRight,
  Search,
  ChevronUp,
  ChevronDown,
  Copy,
  Highlighter,
  Minus,
  Plus,
  RefreshCw,
  ArrowRight,
  X,
  History,
  ListFilter,
} from '@lucide/vue'
import {
  useLoader,
  request,
  post,
  remove,
  workPath,
  notify,
  report,
  refreshWorks,
  usePreference,
} from '../api'
import {
  bookRoute,
  initialChapter,
  remember,
  lastChapter,
  chapterTitle,
  glossaryRows,
  nextPending,
  rowChanges,
} from '../book'
import { copyText, englishText, termMatcher } from '../text'
import { finished, running } from '../jobs'
import { paragraphRow } from '../story'
import { inspectStory, storyVisit } from '../storyVisit'
import ReaderRows from '../components/ReaderRows.vue'
import ChapterPicker from '../components/ChapterPicker.vue'
import RowEditor from '../components/RowEditor.vue'
import ChapterActions from '../components/ChapterActions.vue'
import ContinuityPanel from '../components/ContinuityPanel.vue'
import TermDialog from '../components/TermDialog.vue'
import LoadingState from '../components/LoadingState.vue'

const props = defineProps({ work: { type: String, required: true }, num: String })
const router = useRouter()
const route = useRoute()
const visit = storyVisit(router)
const base = workPath(props.work)
const { busy, error, load } = useLoader()
const chapters = shallowRef([])
const chapter = shallowRef(null)
const selected = ref(new Set())
const picking = ref(false)
const memoryEnabled = usePreference('memory.' + props.work, true, { syncTabs: true })
const reading = ref(null)
const toolbar = ref(null)
const showingTerm = ref(null)
const selectedText = ref('')
function clearText() {
  selectedText.value = ''
  window.getSelection()?.removeAllRanges()
}
function specify(term = '') {
  showingTerm.value = { chapter: chapter.value.num, term }
  clearText()
}
const continuity = ref(null)
const focus = ref(null)
const savingExamples = ref(false)
function showTools(tab = 'memory', name = '') {
  continuity.value?.open(tab, name)
  clearText()
}
async function rememberRows() {
  if (savingExamples.value) return
  const rows = [...selected.value]
  const page = chapter.value
  if (rows.length > 40) return notify('每次最多保存 40 条译例', 'error')
  if (
    !rows.length ||
    !confirm(
      '确认这 ' +
        rows.length +
        ' 行已校对？后续章节会按需向翻译模型提供中英对照，原句或译文变动后自动停用。',
    )
  )
    return
  savingExamples.value = true
  try {
    await post(base + '/memory', {
      action: 'remember',
      version: page.insights.memory_version,
      chapter: page.num,
      chapter_version: page.version,
      rows,
    })
    picking.value = false
    notify('已保存 ' + rows.length + ' 条译例，可在「记忆与校对」中管理')
    await refresh()
  } catch (e) {
    report(e)
  } finally {
    savingExamples.value = false
  }
}
function inspectAt({ number, row, paragraph, side, version, tab = 'review', storyState }) {
  const page = chapter.value
  if (
    storyState &&
    inspectStory(router, props.work, { number, paragraph, row, side, storyState }, readingPlace())
  )
    return
  if (number !== page.num) {
    router.push({
      ...bookRoute(props.work, 'reader', number),
      query: { inspect: tab, row, paragraph, side, revision: version },
    })
    return
  }
  if (version && version !== page.version) {
    if (tab === 'story' && visit.returnLabel) {
      notify('章节已改动，请重新扫描全书。', 'error')
      return router.back()
    }
    notify('章节已改动，已重新校对，请在当前结果中选择', 'error')
    return showTools('review')
  }
  if (paragraph) row = paragraphRow(page.rows, paragraph, side)
  if (!row || !page.rows[row - 1]) {
    if (tab === 'story' && visit.returnLabel) {
      notify('原文位置已变化，请重新核对出处。', 'error')
      return router.back()
    }
    return showTools(tab)
  }
  picking.value = false
  if (page.en_paragraphs && page.zh_paragraphs) mode.value = 'both'
  const note = tab === 'review' && page.insights?.issues.find((item) => item.row === row)
  focus.value = { row, tab, storyState, message: note ? note.reasons.join(' · ') : '' }
  nextTick(() => reading.value?.locate(row))
}
function returnToTools() {
  if (focus.value.tab === 'story') {
    if (focus.value.storyState) return continuity.value.open('story', '', focus.value.storyState)
    if (visit.returnLabel) return router.back()
  }
  showTools(focus.value.tab)
}
async function toolSaved(changed) {
  await refresh(!!changed)
  if (changed) refreshWorks()
}
const deleting = ref(false)
const editing = ref(null)
const changes = shallowRef(new Map())
const comparing = ref(false)
const changeIndex = ref(-1)
const selectionIndex = ref(-1)
const query = ref('')
const searching = ref(false)
const searchBox = ref(null)
function toggleSearch() {
  searching.value = !searching.value
  if (searching.value) nextTick(() => searchBox.value?.focus())
  else query.value = ''
}
const current = ref(0)
const hits = ref(0)
const size = usePreference('size', 17, { validate: (n) => Number.isInteger(n) && n >= 13 && n <= 26 })
const mode = usePreference('mode', 'both', { choices: ['zh', 'en', 'both'] })
const highlight = usePreference('terms', true)
const matcher = computed(() =>
  chapter.value ? termMatcher(chapter.value.terms, chapter.value.rows) : null,
)
const index = computed(() => chapters.value.findIndex((c) => c.num === chapter.value?.num))
const gaps = computed(() => chapter.value?.rows.filter((r) => r.gap).length || 0)
const glossary = computed(() => glossaryRows(chapter.value?.glossary, chapter.value?.num))
const next = computed(() => nextPending(chapters.value, chapter.value?.num))
const view = computed(() =>
  !chapter.value?.en_paragraphs ? 'zh' : !chapter.value.zh_paragraphs ? 'en' : mode.value,
)
const selectable = computed(
  () =>
    chapter.value?.zh_paragraphs &&
    chapter.value.en_paragraphs &&
    !busy.value &&
    !deleting.value &&
    !error.value &&
    !running.value,
)
let disposed = false
function readingPlace() {
  return {
    work: props.work,
    num: chapter.value.num,
    version: chapter.value.version,
    point: reading.value?.anchor(),
    rows: [...selected.value],
    picking: picking.value,
  }
}
onBeforeUnmount(() => {
  disposed = true
  if (chapter.value) place = readingPlace()
})
function restore(page) {
  const savedPlace = visit.reader || place
  place = null
  if (
    !savedPlace ||
    savedPlace.work !== props.work ||
    savedPlace.num !== page.num ||
    savedPlace.version !== page.version
  )
    return
  if (savedPlace.picking && !running.value) {
    selected.value = new Set(savedPlace.rows)
    picking.value = true
  }
  nextTick(() => reading.value?.restore(savedPlace.point))
}
function adjustReading(setting, delta) {
  const point = reading.value?.anchor()
  if (setting === 'size') size.value += delta
  else mode.value = setting
  nextTick(() => reading.value?.restore(point))
}
function locateSelection() {
  const rows = [...selected.value].sort((a, b) => a - b)
  selectionIndex.value = (selectionIndex.value + 1) % rows.length
  reading.value?.locate(rows[selectionIndex.value])
}
function locateChange(step) {
  if (view.value === 'zh') mode.value = 'both'
  const rows = [...changes.value.keys()]
  changeIndex.value =
    changeIndex.value < 0
      ? step > 0
        ? 0
        : rows.length - 1
      : (changeIndex.value + step + rows.length) % rows.length
  nextTick(() => reading.value?.locate(rows[changeIndex.value]))
}
function toggleCompare() {
  comparing.value = !comparing.value
  locateChange(changeIndex.value < 0 ? 1 : 0)
}
function clearChanges() {
  comparing.value = false
  changeIndex.value = -1
  changes.value = new Map()
}
async function saved(data) {
  const row = editing.value
  editing.value = null
  picking.value = false
  notify(data.changed ? '已保存第 ' + row + ' 行，原译文已备份' : '译文未改动')
  await refresh(data.changed)
  refreshWorks()
}

function refresh(animate = false) {
  return load(
    async (signal) => {
      const { chapters: list } = await request(base + '/chapters', { signal })
      const n = initialChapter(
        list.map((c) => c.num),
        visit.reader?.num ?? props.num,
        lastChapter(props.work),
      )
      const page = n == null ? null : await request(base + '/chapter/' + n, { signal })
      return { list, page }
    },
    ({ list, page }) => {
      const previous = chapter.value
      if (!previous && visit.returnLabel && Number(props.num) !== page?.num) {
        notify('出处章节已不存在，请重新核对。', 'error')
        return router.back()
      }
      const point = reading.value?.anchor()
      if (previous?.version !== page?.version || animate) clearChanges()
      if (animate && page && previous?.num === page.num) {
        if (previous.en_paragraphs) {
          changes.value = rowChanges(previous.rows, page.rows)
          if (!changes.value.size) notify('本次处理保留了原译文')
        }
        if (!previous.en_paragraphs && page.en_paragraphs && mode.value === 'zh') mode.value = 'both'
      }
      chapters.value = list
      chapter.value = page
      if (previous?.version !== page?.version) focus.value = null
      if (page) {
        if (!previous && visit.reader?.num === page.num) {
          restore(page)
          nextTick(() => continuity.value?.open('story', '', visit.storyState))
        } else if (
          !previous &&
          ['review', 'memory', 'recall', 'story'].includes(route.query.inspect) &&
          Number(props.num) === page.num
        ) {
          place = null
          nextTick(() =>
            inspectAt({
              number: page.num,
              row: Number(route.query.row),
              paragraph: Number(route.query.paragraph),
              side: route.query.side,
              version: route.query.revision,
              tab: route.query.inspect,
            }),
          )
        } else if (!previous) restore(page)
        else if (previous.num === page.num) nextTick(() => reading.value?.restore(point))
        remember(props.work, page.num)
        if (props.num && Number(props.num) !== page.num)
          router.replace(bookRoute(props.work, 'reader', page.num))
      }
    },
  )
}
refresh()
watch(finished, async (meta) => {
  if (
    meta.work === props.work &&
    (meta.chapter == null || !chapter.value || meta.chapter === chapter.value.num)
  ) {
    const earlier = chapter.value?.insights?.pending?.length || 0
    await refresh(meta.state === 'done' && !['index-book', 'observe'].includes(meta.kind))
    if (meta.state === 'failed') {
      if (chapter.value?.insights?.pending?.length > earlier) {
        notify(
          chapter.value.en_paragraphs
            ? '已保留原稿。打开「核对候选稿」查看原因并比较译文。'
            : '初译待确认。打开「查看初译」对照原文并保存。',
          'error',
        )
      } else notify('任务失败，请点顶栏铃铛查看详情。', 'error')
    }
    if (meta.state === 'cancelled') notify('已取消任务')
  } else if (meta.work === props.work) refresh()
})
function go(n) {
  if (n != null) router.push(bookRoute(props.work, 'reader', n))
}
function step(delta) {
  go(chapters.value[index.value + delta]?.num)
}
function toggle(row) {
  if (!selectable.value) return
  picking.value = true
  selectionIndex.value = -1
  if (selected.value.has(row)) selected.value.delete(row)
  else {
    selected.value.add(row)
    nextTick(() => {
      const dock = document.querySelector('.pick-tools')
      if (dock) reading.value?.showAbove(row, dock.getBoundingClientRect().top)
    })
  }
}
function matches(position, total) {
  current.value = position
  hits.value = total
}
function jump(step) {
  reading.value?.jump(step)
}
function onSearch(e) {
  if (e.isComposing) return
  if (e.key === 'Escape') {
    e.preventDefault()
    if (!query.value) searching.value = false
    query.value = ''
  }
  if (['ArrowDown', 'ArrowUp', 'Enter'].includes(e.key)) {
    e.preventDefault()
    jump(e.key === 'ArrowUp' || (e.key === 'Enter' && e.shiftKey) ? -1 : 1)
  }
}
async function copy() {
  try {
    const text = englishText(chapter.value.rows)
    if (!text) return
    await copyText(text + '\n')
    notify('已复制本章英文译文')
  } catch (e) {
    report(e)
  }
}
async function deleteChapter() {
  const { num, version } = chapter.value
  if (
    !confirm(
      `确定删除《${props.work}》的${chapterTitle(num)}？原文、译文、精修批注和本章术语文件将先备份到 .backups 再删除。`,
    )
  )
    return
  const next = chapters.value[index.value + 1] ?? chapters.value[index.value - 1]
  deleting.value = true
  try {
    await remove(base + '/chapter/' + num, { version, include_glossary: true })
    remember(props.work, next?.num)
    notify('已备份并删除' + chapterTitle(num))
    await refreshWorks()
    if (!disposed)
      await router.replace(
        next
          ? bookRoute(props.work, 'reader', next.num)
          : { ...bookRoute(props.work, 'edit'), query: { new: '1', side: 'origin' } },
      )
  } catch (e) {
    report(e)
  } finally {
    deleting.value = false
  }
}

function termSaved() {
  showingTerm.value = null
  refresh()
}
</script>
<template>
  <LoadingState v-if="!chapter && (busy || error)" :error="error" @retry="refresh()" />
  <div v-else-if="!chapter" class="card empty">
    这部作品还没有章节。<RouterLink class="button primary" :to="bookRoute(work, 'edit')"
      >新建章节 <ArrowRight
    /></RouterLink>
  </div>
  <template v-else>
    <h1 class="sr-only">{{ work }} · {{ chapterTitle(chapter.num) }} · 中英对照</h1>
    <div class="row wrap between chapter-nav">
      <div class="row tight">
        <button class="icon" :disabled="index <= 0" aria-label="上一章" @click="step(-1)">
          <ChevronLeft />
        </button>
        <ChapterPicker :work="work" :chapters="chapters" :current="chapter.num" @go="go" />
        <button
          class="icon"
          :disabled="index === chapters.length - 1"
          aria-label="下一章"
          @click="step(1)"
        >
          <ChevronRight />
        </button>
        <button
          class="icon ghost reload-large"
          title="刷新章节"
          aria-label="刷新章节"
          @click="refresh()"
          :disabled="busy"
        >
          <RefreshCw :class="{ spin: busy }" />
        </button>
      </div>
      <div class="row wrap tight chapter-info">
        <span class="badge" :class="{ positive: chapter.has_translated }">{{
          chapter.has_translated ? '已翻译' : '待翻译'
        }}</span>
        <small
          >{{ chapter.zh_chars.toLocaleString() }} 字 · {{ chapter.en_words.toLocaleString() }} 词</small
        >
        <small class="warn" v-if="gaps && chapter.has_translated">{{ gaps }} 行单侧缺段</small>
        <small v-if="chapter.refine_count" :title="chapter.refine_updated"
          >{{ chapter.refine_count }} 条批注</small
        >
        <button class="small next-pending" v-if="next != null && !picking" @click="go(next)">
          <ListFilter />待译 · {{ chapterTitle(next) }}<ArrowRight />
        </button>
      </div>
    </div>
    <p v-if="error" class="alert">{{ error }} <button @click="refresh()">刷新章节</button></p>
    <div ref="toolbar" class="reader-toolbar">
      <ChapterActions
        :work="work"
        :chapter="chapter"
        v-model:selected="selected"
        v-model:picking="picking"
        v-model:memory-enabled="memoryEnabled"
        :disabled="busy || deleting || savingExamples || !!error"
        @add="specify()"
        @delete="deleteChapter"
        @refresh="refresh()"
        @edit="editing = $event"
        @locate="locateSelection"
        @tools="showTools"
        @remember="rememberRows"
      />
      <div class="reader-tools row between wrap">
        <div class="row tight wrap">
          <div class="segments" v-if="chapter.zh_paragraphs && chapter.en_paragraphs">
            <button
              v-for="(label, id) in { both: '对照', zh: '原文', en: '译文' }"
              :key="id"
              :aria-pressed="mode === id"
              @click="adjustReading(id)"
            >
              {{ label }}
            </button>
          </div>
          <div class="row tight sizing">
            <button
              class="icon ghost"
              aria-label="缩小字号"
              :disabled="size <= 13"
              @click="adjustReading('size', -1)"
            >
              <Minus />
            </button>
            <small>{{ size }}</small>
            <button
              class="icon ghost"
              aria-label="放大字号"
              :disabled="size >= 26"
              @click="adjustReading('size', 1)"
            >
              <Plus />
            </button>
          </div>
          <button
            class="small tool-label"
            :aria-label="'术语高亮 ' + chapter.terms.length"
            :aria-pressed="highlight"
            title="术语双向高亮，虚线表示译文中未出现"
            @click="highlight = !highlight"
          >
            <Highlighter /><span>术语 {{ chapter.terms.length }}</span>
          </button>
          <button
            class="small tool-label"
            aria-label="复制英文"
            title="复制英文"
            v-if="chapter.en_paragraphs"
            @click="copy"
          >
            <Copy /><span>复制英文</span>
          </button>
          <button
            class="small tool-label search-toggle"
            aria-label="查找本章"
            :aria-expanded="searching"
            @click="toggleSearch"
          >
            <Search />
          </button>
        </div>
        <div class="row tight searchbar" :class="{ expanded: searching }">
          <label class="search flex"
            ><Search /><input
              ref="searchBox"
              type="search"
              v-model="query"
              placeholder="本章搜索"
              aria-label="本章搜索"
              @keydown="onSearch"
          /></label>
          <small v-if="query">{{ current }} / {{ hits }}</small>
          <button class="icon ghost" :disabled="!hits" aria-label="上一个匹配" @click="jump(-1)">
            <ChevronUp />
          </button>
          <button class="icon ghost" :disabled="!hits" aria-label="下一个匹配" @click="jump(1)">
            <ChevronDown />
          </button>
        </div>
      </div>
    </div>
    <div class="review-banner row wrap between" v-if="chapter.insights?.pending.length">
      <span class="flex warn">
        {{ chapter.en_paragraphs ? '已保留原稿' : '初译待确认' }} ·
        {{ chapter.insights.pending[0].reason }}
      </span>
      <button class="small" @click="showTools('review')">
        {{ chapter.en_paragraphs ? '核对候选稿' : '查看初译' }} · {{ chapter.insights.pending.length }}
      </button>
    </div>
    <p v-if="chapter.insights?.warning" class="alert">{{ chapter.insights.warning }}</p>
    <ContinuityPanel
      ref="continuity"
      :work="work"
      :chapter="chapter"
      :selected="[...selected]"
      :memory-enabled="memoryEnabled"
      @jump="inspectAt"
      @saved="toolSaved"
    />
    <div class="card manuscript">
      <div class="column-heading" :class="view">
        <span v-if="view !== 'en'">中文原文 · {{ chapter.zh_paragraphs }} 段</span>
        <span v-if="view !== 'zh'">英文译文 · {{ chapter.en_paragraphs }} 段</span>
      </div>
      <ReaderRows
        ref="reading"
        :toolbar="toolbar"
        :rows="chapter.rows"
        :focus-row="focus?.row"
        :mode="view"
        :query="query.trim()"
        :matcher="highlight ? matcher : null"
        :chosen="selected"
        :picking="picking"
        :size="size"
        :changes="changes"
        :comparing="comparing && !picking"
        :selectable="!!selectable"
        @matches="matches"
        @selection="selectedText = $event"
        @toggle="toggle"
      />
      <div v-if="!chapter.rows.length" class="empty">章节内容为空</div>
    </div>
    <div class="row wrap between chapter-end">
      <button :disabled="index <= 0" @click="step(-1)"><ChevronLeft />上一章</button>
      <button v-if="next != null && !picking" class="small ghost next-pending" @click="go(next)">
        待译 · {{ chapterTitle(next) }}
      </button>
      <small v-else>{{ index + 1 }} / {{ chapters.length }}</small>
      <button :disabled="index >= chapters.length - 1" @click="step(1)">下一章<ChevronRight /></button>
    </div>
    <div
      v-if="selectedText && !picking && !running"
      role="group"
      aria-label="选词操作"
      class="reader-dock term-tools row tight"
    >
      <span class="truncate">{{ selectedText }}</span>
      <button class="small primary" @mousedown.prevent @click="specify(selectedText)">
        <Plus />指定术语
      </button>
      <button
        v-if="selectedText.length <= 32"
        class="small"
        @mousedown.prevent
        @click="showTools('recall', selectedText)"
      >
        查上下文
      </button>
      <button
        v-if="selectedText.length <= 32 && /[\u3400-\u9fff]/.test(selectedText)"
        class="small"
        @mousedown.prevent
        @click="showTools('memory', selectedText)"
      >
        建记忆卡
      </button>
      <button class="icon ghost" aria-label="取消选词" @mousedown.prevent @click="clearText">
        <X />
      </button>
    </div>
    <div
      role="group"
      v-else-if="focus && !picking && (!running || (focus.tab === 'story' && visit.returnLabel))"
      class="reader-dock review-tools row tight wrap"
      aria-label="定位校对行"
    >
      <span class="warn">第 {{ focus.row }} 行 {{ focus.message }}</span>
      <button
        class="small"
        v-if="selectable && chapter.rows[focus.row - 1]?.zh"
        @click="editing = focus.row"
      >
        手改译文
      </button>
      <button class="small" @click="returnToTools">
        {{
          focus.tab === 'story' && visit.returnLabel
            ? visit.returnLabel
            : focus.tab === 'review'
              ? '返回校对'
              : '返回记忆与校对'
        }}
      </button>
      <button class="icon ghost" aria-label="结束定位" @click="focus = null"><X /></button>
    </div>
    <div
      role="group"
      v-else-if="changes.size && !picking && !running"
      class="reader-dock change-tools row tight wrap"
      aria-label="核对本次改动"
    >
      <strong role="status">{{
        changeIndex < 0
          ? '有 ' + changes.size + ' 行变化'
          : '变化 ' + (changeIndex + 1) + ' / ' + changes.size
      }}</strong>
      <button class="small" :aria-pressed="comparing" @click="toggleCompare"><History />对比原译</button>
      <button class="icon ghost" aria-label="上一处变化" @click="locateChange(-1)"><ChevronUp /></button>
      <button class="icon ghost" aria-label="下一处变化" @click="locateChange(1)">
        <ChevronDown />
      </button>
      <button class="icon ghost" aria-label="结束对比" @click="clearChanges"><X /></button>
    </div>
    <RowEditor
      v-if="editing != null"
      :work="work"
      :chapter="chapter"
      :number="editing"
      @close="editing = null"
      @saved="saved"
    />
    <details class="card section">
      <summary>
        本章术语 · {{ glossary.length }} 条
        <small v-if="chapter.has_translated && matcher.missing.length"
          >正文中另有 {{ matcher.missing.length }} 个词未匹配到登记译法</small
        >
      </summary>
      <p class="muted" v-if="chapter.has_translated && matcher.missing.length">
        未匹配到的词：{{ matcher.missing.map((t) => t.term).join('、') }}
      </p>
      <dl v-for="(entry, i) in glossary" :key="i">
        <dt>
          {{ entry.term }} <small>{{ entry.context }}</small>
        </dt>
        <dd>{{ entry.translation }}</dd>
      </dl>
      <RouterLink class="text-link" :to="bookRoute(work, 'glossary')"
        >管理作品术语 <ArrowRight
      /></RouterLink>
    </details>
    <TermDialog
      v-if="showingTerm"
      :work="work"
      :initial="showingTerm"
      @close="showingTerm = null"
      @saved="termSaved"
    />
  </template>
</template>
