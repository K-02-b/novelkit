<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { Plus, Search, ArrowUpRight, ChevronRight } from '@lucide/vue'
import { workPath, request, useLoader, usePreference } from '../api'
import { chapterTitle, categories, scopes, glossaryRows, termRows } from '../book'
import { analysisRoute } from '../workSections'
import { finished } from '../jobs'
import LoadingState from '../components/LoadingState.vue'
import TermDialog from '../components/TermDialog.vue'
const props = defineProps({ work: String })
const endpoint = props.work ? workPath(props.work, '/glossary') : '/api/glossary/global'
const { busy, error, load } = useLoader()
const data = shallowRef(null)
const query = ref('')
const tab = usePreference('glossary.tab', 'tracker', {
  scope: () => props.work,
  choices: ['tracker', 'chapters', 'conflicts'],
})
const category = usePreference('glossary.category', '', {
  scope: () => (props.work ? ['work', props.work] : ['global']),
  choices: ['', ...Object.keys(categories)],
})
const filterChapter = ref('')
const dialog = ref(null)
const limit = ref(100)
function saved() {
  dialog.value = null
  refresh()
}
function refresh() {
  load(
    (signal) => request(endpoint, { signal }),
    (response) => {
      data.value = response
    },
  )
}
refresh()
watch(finished, (meta) => {
  if (meta.work === props.work) refresh()
})
const tracker = computed(() => {
  if (!data.value) return []
  if (!props.work) return data.value.entries.flatMap(termRows)
  return glossaryRows(data.value.tracker)
    .filter((e) => e.scope !== 'global')
    .sort((a, b) => a.chapter - b.chapter || a.term.localeCompare(b.term, 'zh'))
})
const grouped = computed(() =>
  Object.entries(data.value?.chapters || {}).flatMap(([n, bucket]) => glossaryRows(bucket, Number(n))),
)
const conflicts = computed(() => [...(data.value?.conflicts || [])].reverse())
const tabs = computed(() => [
  ['tracker', '生效词条', tracker.value.length],
  ['chapters', '按章', grouped.value.length],
  ['conflicts', '冲突记录', conflicts.value.length],
])
const list = computed(
  () => ({ tracker: tracker.value, chapters: grouped.value, conflicts: conflicts.value })[tab.value],
)
const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  return list.value.filter(
    (item) =>
      (!category.value || category.value === item.category) &&
      (tab.value !== 'chapters' ||
        filterChapter.value === '' ||
        Number(filterChapter.value) === item.chapter) &&
      (!q ||
        [item.term, item.translation, item.context, item.new, item.old].some((v) =>
          String(v ?? '')
            .toLowerCase()
            .includes(q),
        )),
  )
})
watch([query, category, tab, filterChapter], () => {
  limit.value = 100
})
</script>
<template>
  <div class="title-row row wrap between">
    <div>
      <p class="eyebrow">{{ work ? 'GLOSSARY' : 'GLOBAL GLOSSARY' }}</p>
      <h1>{{ work ? '作品术语库' : '全局术语库' }}</h1>
    </div>
    <button class="primary" @click="dialog = {}"><Plus />新增词条</button>
  </div>
  <p v-if="work" class="intro">
    整本书的指定译法优先，其次为
    <RouterLink to="/global-glossary" class="text-link">全局术语库 <ArrowUpRight /></RouterLink
    >，再按章节顺序采用最早的登记。需要结合后文选译名时，可进入
    <RouterLink class="text-link" :to="analysisRoute(work, 'plan', 'term')"
      >术语审定 <ArrowUpRight /></RouterLink
    >。
  </p>
  <p v-else class="intro">这里的译法供所有作品共用。单本作品可以在自己的术语库中另行指定。</p>
  <LoadingState v-if="!data" :error="error" @retry="refresh" />
  <template v-else>
    <div v-if="work" class="row wrap tabs">
      <button v-for="[id, title, count] of tabs" :key="id" :aria-pressed="tab === id" @click="tab = id">
        {{ title }} <small>{{ count }}</small>
      </button>
    </div>
    <div class="row wrap filters">
      <label class="search flex"
        ><Search /><input
          type="search"
          aria-label="搜索术语"
          placeholder="搜索原词、译法或语境"
          v-model="query"
      /></label>
      <select v-if="tab === 'chapters'" v-model="filterChapter" aria-label="按章筛选">
        <option value="">全部章节</option>
        <option v-for="n in Object.keys(data.chapters)" :key="n" :value="n">
          {{ chapterTitle(n) }}
        </option>
      </select>
      <select v-model="category" aria-label="术语类别">
        <option value="">全部类别</option>
        <option v-for="(label, id) in categories" :key="id" :value="id">{{ label }}</option>
      </select>
      <small aria-live="polite">{{ filtered.length }} 条</small>
    </div>
    <div v-if="error" class="alert">{{ error }}<button @click="refresh">重试</button></div>
    <div class="card term-list" :aria-busy="busy">
      <div class="empty" v-if="!filtered.length">
        {{ list.length ? '没有匹配的词条' : tab === 'conflicts' ? '暂无冲突记录' : '暂无词条' }}
      </div>
      <template v-else-if="tab === 'conflicts'">
        <div v-for="(item, i) of filtered.slice(0, limit)" :key="i" class="conflict">
          <div>
            <strong>{{ item.term }}</strong> <small>{{ item.context }}</small>
            <p class="muted">{{ chapterTitle(item.chapter) }} · {{ item.time }}</p>
          </div>
          <span>{{ item.old }} <span class="muted">→</span> {{ item.new }}</span>
          <span class="badge"
            >{{ item.action === 'overridden' ? '已更新' : '保留原译' }} ·
            {{
              item.origin === 'chapter' ? chapterTitle(item.origin_chapter) : scopes[item.origin]
            }}</span
          >
        </div>
      </template>
      <template v-else>
        <div class="term-row term-header" aria-hidden="true">
          <span>原词与语境</span><span>译法 / 说明</span><span>类别</span><span>来源</span>
        </div>
        <button
          class="term-row"
          v-for="(entry, i) of filtered.slice(0, limit)"
          :key="i"
          @click="dialog = entry"
        >
          <span
            ><strong>{{ entry.term }}</strong
            ><small v-if="entry.context">{{ entry.context }}</small></span
          >
          <span>{{ entry.translation }}</span>
          <small>{{ categories[entry.category] }}</small>
          <small>{{
            entry.scope === 'chapter' ? chapterTitle(entry.chapter) : scopes[entry.scope]
          }}</small>
          <ChevronRight />
        </button>
      </template>
    </div>
    <button v-if="filtered.length > limit" class="more" @click="limit += 100">
      显示更多（剩余 {{ filtered.length - limit }} 条）
    </button>
  </template>
  <TermDialog
    v-if="dialog"
    :work="work"
    :initial="dialog"
    @close="dialog = null"
    @saved="saved"
    @stale="refresh"
  />
</template>
