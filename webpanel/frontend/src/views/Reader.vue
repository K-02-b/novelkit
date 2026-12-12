<script setup>
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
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
} from '@lucide/vue'
import {
  useLoader,
  request,
  remove,
  workPath,
  notify,
  report,
  refreshWorks,
  usePreference,
} from '../api'
import { bookRoute, initialChapter, remember, lastChapter, chapterTitle, glossaryRows } from '../book'
import { copyText, englishText, termMatcher } from '../text'
import { finished } from '../jobs'
import ReaderRows from '../components/ReaderRows.vue'
import ChapterActions from '../components/ChapterActions.vue'
import TermDialog from '../components/TermDialog.vue'
import LoadingState from '../components/LoadingState.vue'

const props = defineProps({ work: { type: String, required: true }, num: String })
const router = useRouter()
const base = workPath(props.work)
const { busy, error, load } = useLoader()
const chapters = shallowRef([])
const chapter = shallowRef(null)
const selected = ref(new Set())
const picking = ref(false)
const reading = ref(null)
const showingTerm = ref(false)
const deleting = ref(false)
const fresh = ref(new Set())
const query = ref('')
const current = ref(0)
const hits = ref(0)
const size = usePreference('size', 17)
const mode = usePreference('mode', 'both')
const highlight = usePreference('terms', true)
if (!['zh', 'en', 'both'].includes(mode.value)) mode.value = 'both'
size.value = Math.max(13, Math.min(26, size.value))
const matcher = computed(() =>
  chapter.value ? termMatcher(chapter.value.terms, chapter.value.rows) : null,
)
const index = computed(() => chapters.value.findIndex((c) => c.num === chapter.value?.num))
const gaps = computed(() => chapter.value?.rows.filter((r) => r.gap).length || 0)
const glossary = computed(() => glossaryRows(chapter.value?.glossary, chapter.value?.num))
let expiry
let disposed = false
onScopeDispose(() => {
  disposed = true
  clearTimeout(expiry)
})

function refresh(animate = false) {
  return load(
    async (signal) => {
      const { chapters: list } = await request(base + '/chapters', { signal })
      const n = initialChapter(
        list.map((c) => c.num),
        props.num,
        lastChapter(props.work),
      )
      const page = n == null ? null : await request(base + '/chapter/' + n, { signal })
      return { list, page }
    },
    ({ list, page }) => {
      if (animate && page && chapter.value?.num === page.num) {
        const previous = new Set(chapter.value.rows.flatMap((r) => r.en_parts))
        fresh.value = new Set(
          page.rows
            .map((r, i) => (r.en_parts.some((p) => !previous.has(p)) ? i : -1))
            .filter((i) => i >= 0),
        )
        clearTimeout(expiry)
        expiry = setTimeout(() => {
          fresh.value = new Set()
        }, 2400)
      }
      chapters.value = list
      chapter.value = page
      if (page) {
        remember(props.work, page.num)
        if (props.num && Number(props.num) !== page.num)
          router.replace(bookRoute(props.work, 'reader', page.num))
      }
    },
  )
}
refresh()
watch(finished, (meta) => {
  if (
    meta.work === props.work &&
    (meta.chapter == null || !chapter.value || meta.chapter === chapter.value.num)
  )
    refresh(true)
  else if (meta.work === props.work) refresh()
})
function go(n) {
  if (n != null) router.push(bookRoute(props.work, 'reader', n))
}
function step(delta) {
  go(chapters.value[index.value + delta]?.num)
}
function toggle(row) {
  if (selected.value.has(row)) selected.value.delete(row)
  else selected.value.add(row)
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
  if (e.key === 'Escape') query.value = ''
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
  showingTerm.value = false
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
    <div class="row wrap between chapter-nav">
      <div class="row tight">
        <button class="icon" :disabled="index <= 0" aria-label="上一章" @click="step(-1)">
          <ChevronLeft />
        </button>
        <select :value="chapter.num" aria-label="选择章节" @change="go(Number($event.target.value))">
          <option v-for="c in chapters" :key="c.num" :value="c.num">
            {{ chapterTitle(c.num) }} · {{ c.has_translated ? c.en_words + ' 词' : '待翻译' }}
          </option>
        </select>
        <button
          class="icon"
          :disabled="index === chapters.length - 1"
          aria-label="下一章"
          @click="step(1)"
        >
          <ChevronRight />
        </button>
        <button
          class="icon ghost"
          title="刷新章节"
          aria-label="刷新章节"
          @click="refresh()"
          :disabled="busy"
        >
          <RefreshCw :class="{ spin: busy }" />
        </button>
      </div>
      <div class="row wrap tight">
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
      </div>
    </div>
    <p v-if="error" class="alert">{{ error }} <button @click="refresh()">刷新章节</button></p>
    <ChapterActions
      :work="work"
      :chapter="chapter"
      v-model:selected="selected"
      v-model:picking="picking"
      :disabled="busy || deleting || !!error"
      @add="showingTerm = true"
      @delete="deleteChapter"
    />
    <div class="reader-tools row between wrap">
      <div class="row tight wrap">
        <div class="segments">
          <button
            v-for="(label, id) in { both: '对照', zh: '原文', en: '译文' }"
            :key="id"
            :aria-pressed="mode === id"
            @click="mode = id"
          >
            {{ label }}
          </button>
        </div>
        <div class="row tight sizing">
          <button class="icon ghost" aria-label="缩小字号" :disabled="size <= 13" @click="size--">
            <Minus />
          </button>
          <small>{{ size }}</small>
          <button class="icon ghost" aria-label="放大字号" :disabled="size >= 26" @click="size++">
            <Plus />
          </button>
        </div>
        <button
          class="small"
          :aria-pressed="highlight"
          title="术语双向高亮，虚线表示译文中未出现"
          @click="highlight = !highlight"
        >
          <Highlighter />术语 {{ chapter.terms.length }}
        </button>
        <button class="small" :disabled="!chapter.en_paragraphs" @click="copy"><Copy />复制英文</button>
      </div>
      <div class="row tight searchbar">
        <label class="search flex"
          ><Search /><input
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
      <div v-if="picking" class="pick-banner">
        点击行号旁的复选框选择段落，已选 {{ selected.size }} 段。<button
          class="inline"
          @click="picking = false"
        >
          退出选择
        </button>
      </div>
    </div>
    <div class="card manuscript">
      <div class="column-heading" :class="mode">
        <span v-if="mode !== 'en'">中文原文 · {{ chapter.zh_paragraphs }} 段</span>
        <span v-if="mode !== 'zh'">英文译文 · {{ chapter.en_paragraphs }} 段</span>
      </div>
      <ReaderRows
        ref="reading"
        :rows="chapter.rows"
        :mode="mode"
        :query="query.trim()"
        :matcher="highlight ? matcher : null"
        :chosen="selected"
        :picking="picking"
        :size="size"
        :fresh="fresh"
        @matches="matches"
        @toggle="toggle"
      />
      <div v-if="!chapter.rows.length" class="empty">章节内容为空</div>
    </div>
    <div class="row wrap between chapter-end">
      <button :disabled="index <= 0" @click="step(-1)"><ChevronLeft />上一章</button>
      <small>{{ index + 1 }} / {{ chapters.length }}</small>
      <button :disabled="index >= chapters.length - 1" @click="step(1)">下一章<ChevronRight /></button>
    </div>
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
      :initial="{ chapter: chapter.num }"
      @close="showingTerm = false"
      @saved="termSaved"
    />
  </template>
</template>
