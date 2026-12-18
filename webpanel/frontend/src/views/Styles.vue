<script setup>
import { computed, ref, onMounted, watch } from 'vue'
import { useRoute, useRouter, onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { BookOpen, NotebookPen, BookMarked, Library, Plus, Search, ArrowLeft } from '@lucide/vue'
import { notify, request, useLoader, usePreference } from '../api'
import { bookRoute, chapterTitle } from '../book'
import { sourceName, hasTag, uniqueTags } from '../styleRefs'
import ImportStyle from '../components/ImportStyle.vue'
import StyleDetail from '../components/StyleDetail.vue'
import StylePolicy from '../components/StylePolicy.vue'
import LoadingState from '../components/LoadingState.vue'
import '../styles.css'
const route = useRoute()
const router = useRouter()
const target = typeof route.query.work === 'string' ? route.query.work : ''
const origin =
  typeof route.query.chapter === 'string' && /^\d+$/.test(route.query.chapter) ? route.query.chapter : ''
const collecting = route.query.collect === '1' && !!target && !!origin
const addingFile = route.query.add === '1'
const returnRoute = bookRoute(target, 'reader', origin)
const preferredTab = usePreference('styles.tab', 'library', { choices: ['policy', 'library'] })
const tab = ref(route.query.book || collecting || addingFile ? 'library' : target ? 'policy' : preferredTab.value)
const books = ref([])
const tags = computed(() => uniqueTags(books.value.flatMap((b) => b.tags)))
const keyword = ref('')
const tag = ref('')
const source = usePreference('styles.source', '', { choices: ['', 'original', 'translation'] })
const filter = ref(route.query.book ? '' : source.value)
const activeId = ref(route.query.book || '')
const active = computed(() => books.value.find((b) => b.id === activeId.value))
const filtered = computed(() =>
  books.value.filter(
    (b) =>
      (!tag.value || hasTag(b.tags, tag.value)) &&
      (!filter.value || b.kind === filter.value) &&
      [b.title, ...b.tags].join(' ').toLowerCase().includes(keyword.value.trim().toLowerCase()),
  ),
)
const adding = ref('')
const selectedWork = ref(target)
const selectedChapter = ref(origin)
const initialPins = ref([])
const initialGenres = ref([])
const dirty = ref(false)
const saving = ref(false)
const { busy, error, load } = useLoader()
watch([filtered, dirty, saving], ([list, editing, pending]) => {
  if (!editing && !pending && !list.some((entry) => entry.id === activeId.value))
    activeId.value = list[0]?.id || ''
})
// Tab can focus a field the browser considers visible behind a sticky footer.
function revealControl({ target }) {
  if (!target.matches(':focus-visible')) return
  const footer = target
    .closest('.style-detail, .style-config, .style-dialog')
    ?.querySelector('.style-save')
  if (!footer || footer.contains(target)) return
  if (target.getBoundingClientRect().bottom > footer.getBoundingClientRect().top - 8)
    target.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}
function rememberTarget(name, num) {
  selectedWork.value = name
  selectedChapter.value = num == null ? '' : String(num)
}
function allow() {
  if (saving.value) return false
  return !dirty.value || confirm('还有未保存的更改，确定离开吗？')
}
onBeforeRouteLeave(allow)
onBeforeRouteUpdate(allow)
function go(next, { pins = [], genres = [] } = {}) {
  if (tab.value === next || !allow()) return
  dirty.value = false
  initialPins.value = pins
  initialGenres.value = genres
  tab.value = next
  if (!target && !route.query.book) preferredTab.value = next
  window.scrollTo({ top: 0 })
}
function choose(id) {
  if (activeId.value === id || !allow()) return
  dirty.value = false
  activeId.value = id
}
function refresh(id = activeId.value) {
  return load(
    (signal) => request('/api/styles', { signal }),
    (data) => {
      books.value = data.books
      activeId.value = data.books.some((b) => b.id === id) ? id : data.books[0]?.id || ''
      if (!hasTag(tags.value, tag.value)) tag.value = ''
    },
  )
}
onMounted(async () => {
  await refresh()
  if (!error.value && (collecting || addingFile)) openAdd(collecting ? 'translation' : 'original')
})
function openAdd(kind = 'original') {
  if (!allow()) return
  adding.value = kind
}
function cancelAdd() {
  adding.value = ''
  if (collecting) router.replace(returnRoute)
  else if (addingFile) router.replace({ name: 'styles' })
}
function added(b) {
  adding.value = ''
  dirty.value = false
  notify('已加入参考库，未调用模型')
  if (collecting || addingFile) {
    router.replace({
      name: 'styles',
      query: { ...(target && { work: target, chapter: origin }), book: b.id },
    })
    return
  }
  tab.value = 'library'
  keyword.value = filter.value = tag.value = ''
  refresh(b.id)
  window.scrollTo({ top: 0 })
}
function applied(shouldReturn) {
  initialPins.value = []
  initialGenres.value = []
  if (shouldReturn) router.replace(returnRoute)
}
function updated(b) {
  const i = books.value.findIndex((entry) => entry.id === b.id)
  if (i >= 0) books.value[i] = { ...b, count: b.chapters.length }
  if (!hasTag(tags.value, tag.value)) tag.value = ''
}
function dropped() {
  dirty.value = false
  refresh('')
  notify('参考书已移到回收站')
}
</script>
<template>
  <div class="style-page stack" @focusin="revealControl">
    <div class="row wrap between">
      <div>
        <RouterLink v-if="target" class="text-link small" :to="returnRoute"
          ><ArrowLeft />返回《{{ target }}》{{ origin ? chapterTitle(origin) : '' }}</RouterLink
        >
        <h1>文风参考库</h1>
      </div>
      <button
        v-if="tab === 'library' || books.length"
        :class="{ primary: tab === 'library' }"
        :disabled="saving || busy"
        @click="openAdd()"
      >
        <Plus />添加参考书
      </button>
    </div>
    <div class="row wrap between">
      <div class="segments">
        <button :aria-pressed="tab === 'library'" @click="go('library')"><Library />参考书库</button>
        <button :aria-pressed="tab === 'policy'" @click="go('policy')"><BookMarked />作品参考</button>
      </div>
      <small>{{ books.length }} 部参考书 · {{ tags.length }} 个分类</small>
    </div>
    <LoadingState v-if="busy || error" :error="error" @retry="refresh()" />
    <template v-else-if="tab === 'library'">
      <div v-if="!books.length" class="card section style-welcome">
        <div class="style-emblem"><NotebookPen :size="32" /></div>
        <h2>从你认可的英文写法开始</h2>
        <p>
          上传一部英文小说，或选几章自己校对过的译文。为参考书添加分类，提炼对白、节奏和叙事习惯，再按作品选择要沿用的写法。
        </p>
        <button @click="openAdd()"><Plus />添加第一部参考书</button>
        <small>导入时只保存到工作区，作品默认不使用参考库。</small>
      </div>
      <div v-else-if="!((collecting || addingFile) && adding)" class="style-grid">
        <aside class="style-catalog stack" aria-label="参考书列表">
          <fieldset class="stack tight" :disabled="dirty || saving">
            <label class="search"
              ><Search /><input
                v-model="keyword"
                type="search"
                placeholder="搜索书名、分类"
                aria-label="搜索参考书"
            /></label>
            <div class="row tight">
              <select v-model="filter" class="flex" aria-label="按来源筛选" @change="source = $event.target.value">
                <option value="">全部来源</option>
                <option value="original">英文原作</option>
                <option value="translation">已有译文</option>
              </select>
              <select v-model="tag" class="flex" aria-label="按分类筛选">
                <option value="">全部分类</option>
                <option v-for="t in tags" :key="t">{{ t }}</option>
              </select>
            </div>
          </fieldset>
          <div class="style-books">
            <button
              type="button"
              v-for="b in filtered"
              :key="b.id"
              :aria-pressed="activeId === b.id"
              class="style-book"
              @click="choose(b.id)"
            >
              <BookOpen /><span class="flex"
                ><strong>{{ b.title }}</strong
                ><small>{{ sourceName(b.kind) }} · {{ b.count }} 章</small>
                <small class="truncate" v-if="b.tags.length">{{ b.tags.join(' / ') }}</small></span
              >
            </button>
            <p class="quiet" v-if="!filtered.length">没有符合条件的参考书</p>
          </div>
        </aside>
        <StyleDetail
          v-if="active"
          :key="activeId"
          :id="activeId"
          :target="selectedWork"
          :tags="tags"
          @update="updated"
          @dropped="dropped"
          @use="go('policy', $event)"
          @dirty="dirty = $event"
          @busy="saving = $event"
        />
        <div v-else class="card empty"><Search />没有符合条件的参考书，请调整筛选。</div>
      </div>
    </template>
    <StylePolicy
      v-else
      :target-work="selectedWork"
      :chapter="selectedChapter"
      @target="rememberTarget"
      :books="books"
      :tags="tags"
      :initial-pins="initialPins"
      :initial-genres="initialGenres"
      :return-work="target"
      :return-chapter="origin"
      @applied="applied"
      @add="openAdd"
      @dirty="dirty = $event"
      @busy="saving = $event"
    />
    <ImportStyle
      v-if="adding"
      :tags="tags"
      :source="selectedWork"
      :initial-mode="adding"
      :source-chapter="collecting ? Number(origin) : null"
      @saved="added"
      @close="cancelAdd"
    />
  </div>
</template>
