<script setup>
import { computed, ref, onMounted, watch } from 'vue'
import { useRoute, onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { BookOpen, NotebookPen, BookMarked, Library, Plus, Search, ArrowLeft } from '@lucide/vue'
import { notify, request, useLoader } from '../api'
import { bookRoute } from '../book'
import { sourceName } from '../styleRefs'
import ImportStyle from '../components/ImportStyle.vue'
import StyleDetail from '../components/StyleDetail.vue'
import StylePolicy from '../components/StylePolicy.vue'
import LoadingState from '../components/LoadingState.vue'
import '../styles.css'
const route = useRoute()
const target = typeof route.query.work === 'string' ? route.query.work : ''
const origin = typeof route.query.chapter === 'string' ? route.query.chapter : ''
const tab = ref(target ? 'policy' : 'library')
const books = ref([])
const tags = computed(() => [...new Set(books.value.flatMap((b) => b.tags))])
const keyword = ref('')
const tag = ref('')
const filter = ref('')
const activeId = ref('')
const active = computed(() => books.value.find((b) => b.id === activeId.value))
const filtered = computed(() =>
  books.value.filter(
    (b) =>
      (!tag.value || b.tags.includes(tag.value)) &&
      (!filter.value || b.kind === filter.value) &&
      [b.title, ...b.tags].join(' ').toLowerCase().includes(keyword.value.trim().toLowerCase()),
  ),
)
const adding = ref(false)
const selectedWork = ref(target)
const selectedChapter = ref(origin)
const initialPins = ref([])
const dirty = ref(false)
const saving = ref(false)
const { busy, error, load } = useLoader()
watch([filtered, dirty, saving], ([list, editing, pending]) => {
  if (!editing && !pending && !list.some((entry) => entry.id === activeId.value))
    activeId.value = list[0]?.id || ''
})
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
function go(next, pins = []) {
  if (tab.value === next || !allow()) return
  dirty.value = false
  initialPins.value = pins
  tab.value = next
}
function choose(id) {
  if (activeId.value === id || !allow()) return
  dirty.value = false
  activeId.value = id
}
function refresh(id = activeId.value) {
  load(
    (signal) => request('/api/styles', { signal }),
    (data) => {
      books.value = data.books
      activeId.value = data.books.some((b) => b.id === id) ? id : data.books[0]?.id || ''
      if (!tags.value.includes(tag.value)) tag.value = ''
    },
  )
}
onMounted(() => refresh())
function openAdd() {
  if (!allow()) return
  adding.value = true
}
function added(b) {
  adding.value = false
  dirty.value = false
  tab.value = 'library'
  keyword.value = filter.value = tag.value = ''
  refresh(b.id)
  notify('已加入参考库，未调用模型')
}
function updated(b) {
  const i = books.value.findIndex((entry) => entry.id === b.id)
  if (i >= 0) books.value[i] = { ...b, count: b.chapters.length }
  if (!tags.value.includes(tag.value)) tag.value = ''
}
function dropped() {
  dirty.value = false
  refresh('')
  notify('参考书已移到回收站')
}
</script>
<template>
  <div class="style-page stack">
    <div class="row wrap between">
      <div>
        <RouterLink v-if="target" class="text-link small" :to="bookRoute(target, 'reader', origin)"
          ><ArrowLeft />返回 {{ target }}</RouterLink
        >
        <h1>文风参考库</h1>
      </div>
      <button v-if="tab === 'library'" class="primary" :disabled="saving" @click="openAdd">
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
        <button @click="openAdd"><Plus />添加第一部参考书</button>
        <small>导入时只保存到工作区，作品默认不使用参考库。</small>
      </div>
      <div v-else class="style-grid">
        <aside class="style-catalog stack">
          <fieldset class="stack tight" :disabled="dirty || saving">
            <label class="search"
              ><Search /><input
                v-model="keyword"
                type="search"
                placeholder="搜索书名、分类"
                aria-label="搜索参考书"
            /></label>
            <div class="row tight">
              <select v-model="filter" class="flex" aria-label="按来源筛选">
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
      :work="selectedWork"
      :chapter="selectedChapter"
      @target="rememberTarget"
      :books="books"
      :tags="tags"
      :initial-pins="initialPins"
      @applied="initialPins = []"
      @library="go('library')"
      @dirty="dirty = $event"
      @busy="saving = $event"
    />
    <ImportStyle v-if="adding" :tags="tags" :source="target" @saved="added" @close="adding = false" />
  </div>
</template>
