<script setup>
import { computed, ref } from 'vue'
import {
  Plus,
  NotebookPen,
  Bookmark,
  ArrowRight,
  Search,
  Library,
  CheckCheck,
  Hourglass,
  BookOpen,
  RefreshCw,
  BookA,
  PenLine,
  FolderCog,
} from '@lucide/vue'
import { useRouter } from 'vue-router'
import { workspace, refreshWorks, post, notify, report, usePreference } from '../api'
import { bookRoute, chapterTitle, percent, lastChapter, recentWork } from '../book'
import LoadingState from '../components/LoadingState.vue'
import WorkManager from '../components/WorkManager.vue'
const router = useRouter()
const importing = ref(false)
async function importSample() {
  if (importing.value) return
  importing.value = true
  try {
    const sample = await post('/api/import/sample')
    await refreshWorks()
    if (router.currentRoute.value.name !== 'overview') return
    await router.push(bookRoute(sample.work, 'reader', 1))
    notify('已导入示例。试着点第 2 行，手改一句译文。')
  } catch (e) {
    report(e)
  } finally {
    importing.value = false
  }
}
const query = ref('')
const filter = usePreference('overview.filter', 'all', { choices: ['all', 'pending', 'review'] })
const managed = ref(null)
const works = computed(() => {
  const search = query.value.trim().toLowerCase()
  const recent = recentWork()
  return workspace.works
    .map((w, i) => ({ ...w, last: lastChapter(w.name), cover: i % 4 }))
    .filter(
      (w) =>
        w.name.toLowerCase().includes(search) &&
        (filter.value === 'all' ||
          (filter.value === 'pending' ? w.pending : w.first_translated != null)),
    )
    .sort((a, b) => Number(b.name === recent) - Number(a.name === recent))
})
function openStyle(w) {
  return {
    name: 'styles',
    query: { work: w.name, chapter: w.next_pending ?? w.last ?? w.first_translated ?? undefined },
  }
}
function clearFilters() {
  query.value = ''
  filter.value = 'all'
}
function afterChange(name) {
  if (name && !name.toLowerCase().includes(query.value.trim().toLowerCase())) query.value = ''
  if (!name && !works.value.length) clearFilters()
}
const totals = computed(() =>
  workspace.works.reduce((t, w) => ({ all: t.all + w.chapters, pending: t.pending + w.pending }), {
    all: 0,
    pending: 0,
  }),
)
const stats = computed(() => [
  {
    id: 'all',
    icon: Library,
    label: '全部作品',
    value: workspace.works.length,
    unit: '部',
    title: '我的作品',
  },
  {
    id: 'review',
    icon: CheckCheck,
    label: '已译章节',
    value: totals.value.all - totals.value.pending,
    unit: '章',
    title: '已有译文的作品',
  },
  {
    id: 'pending',
    icon: Hourglass,
    label: '待翻译',
    value: totals.value.pending,
    unit: '章',
    title: '还有待译章节的作品',
  },
])
</script>
<template>
  <div class="row between wrap title-row">
    <div>
      <p class="eyebrow">LIBRARY</p>
      <h1>作品概览</h1>
    </div>
    <div class="row tight wrap" v-if="workspace.works.length">
      <RouterLink class="button" to="/styles?add=1"><NotebookPen />添加英文参考</RouterLink>
      <RouterLink class="button primary" to="/import"><Plus />导入中文 EPUB</RouterLink>
    </div>
  </div>
  <LoadingState v-if="workspace.loading && !workspace.works.length" />
  <template v-else-if="workspace.works.length">
    <div class="stats card" role="group" aria-label="按进度筛选作品">
      <button
        class="row"
        v-for="s in stats"
        :key="s.label"
        :aria-pressed="filter === s.id"
        :aria-label="s.title"
        @click="filter = s.id"
      >
        <span class="stat-icon"><component :is="s.icon" :size="21" /></span>
        <div>
          <p class="muted">{{ s.label }}</p>
          <b>{{ s.value.toLocaleString() }}</b><small> {{ s.unit }}</small>
        </div>
      </button>
    </div>
    <div class="row between wrap list-title">
      <h2>
        {{ stats.find((s) => s.id === filter).title }} <small>{{ works.length }} 部</small>
      </h2>
      <div class="row tight">
        <label class="search"
          ><Search /><input type="search" placeholder="搜索作品" aria-label="搜索作品" v-model="query"
        /></label>
        <button class="icon" title="刷新作品列表" aria-label="刷新作品列表" @click="refreshWorks">
          <RefreshCw :class="{ spin: workspace.loading }" />
        </button>
      </div>
    </div>
    <div v-if="works.length" class="shelf">
      <article class="card work" v-for="w in works" :key="w.name" :aria-label="w.name">
        <div class="row">
          <RouterLink
            v-if="w.cover_url"
            class="book-cover"
            :to="bookRoute(w.name, 'cover')"
            :title="'《' + w.name + '》总结与封面'"
          >
            <img :src="w.cover_url" :alt="'《' + w.name + '》封面'" loading="lazy" decoding="async" />
          </RouterLink>
          <div v-else class="book" :class="'cover-' + w.cover" aria-hidden="true">
            <BookOpen :size="21" />
          </div>
          <div class="flex">
            <RouterLink class="book-title" :to="bookRoute(w.name)">{{ w.name }}</RouterLink>
            <RouterLink
              v-if="w.last != null"
              class="resume"
              :to="bookRoute(w.name, 'reader', w.last)"
              :title="'继续上次打开的' + chapterTitle(w.last)"
            >
              <Bookmark :size="14" />继续 · {{ chapterTitle(w.last) }}
            </RouterLink>
            <p v-else class="muted">
              {{ w.chapters }} 章 ·
              {{ w.pending ? '还剩 ' + w.pending + ' 章待译' : w.chapters ? '全书已译' : '暂无原文' }}
            </p>
          </div>
          <button
            class="small manage-work"
            aria-haspopup="dialog"
            :title="'管理《' + w.name + '》'"
            @click="managed = w"
          >
            <FolderCog :size="16" />作品管理
          </button>
        </div>
        <div>
          <div class="row between">
            <span>已译 {{ w.chapters - w.pending }} / {{ w.chapters }} 章</span
            ><strong class="accent">{{ percent(w) }}%</strong>
          </div>
          <progress :value="percent(w)" max="100" :aria-label="w.name + '翻译进度'" />
        </div>
        <div class="row wrap tight work-actions">
          <RouterLink
            v-if="filter === 'review'"
            class="text-link"
            :to="bookRoute(w.name, 'reader', w.first_translated)"
          >
            校稿 · {{ chapterTitle(w.first_translated) }} <ArrowRight />
          </RouterLink>
          <RouterLink
            v-else-if="w.next_pending != null"
            class="text-link"
            :to="bookRoute(w.name, 'reader', w.next_pending)"
            >待译 · {{ chapterTitle(w.next_pending) }}<ArrowRight
          /></RouterLink>
          <RouterLink v-else class="text-link" :to="bookRoute(w.name, w.chapters ? 'reader' : 'edit')"
            >{{ w.chapters ? '对照校稿' : '添加章节' }}<ArrowRight
          /></RouterLink>
          <div class="row shortcuts">
            <RouterLink class="ghost small button" :to="openStyle(w)"><NotebookPen />文风</RouterLink>
            <RouterLink class="ghost small button" :to="bookRoute(w.name, 'glossary')"
              ><BookA />术语库
              <small v-if="w.conflicts" class="warn">{{ w.conflicts }} 条记录</small></RouterLink
            >
            <RouterLink class="ghost small button" :to="bookRoute(w.name, 'edit')"
              ><PenLine />编辑</RouterLink
            >
          </div>
        </div>
      </article>
    </div>
    <div v-else class="empty">没有找到匹配的作品<button @click="clearFilters">清空筛选</button></div>
  </template>
  <section v-else-if="!workspace.error" class="card welcome">
    <div>
      <span class="eyebrow">NOVELKIT</span>
      <h2>导入第一部中文小说</h2>
      <p>先预览 EPUB，选好要导入的章节。阅读和手工校稿无需密钥，准备让 AI 翻译时再配置模型。</p>
      <div class="row wrap">
        <RouterLink class="button primary" to="/import">选择 EPUB <ArrowRight /></RouterLink>
        <RouterLink class="button" to="/styles?add=1"><NotebookPen />添加英文参考</RouterLink>
      </div>
      <div class="sample-cta stack tight" v-if="workspace.health.sample_available">
        <button @click="importSample" :disabled="importing">
          <BookOpen />{{ importing ? '正在导入…' : '导入示例《云海来信》' }}
        </button>
        <small>在工作区新建一部两章的短篇。第 1 章可直接校稿，第 2 章可试译。</small>
      </div>
    </div>
    <div class="books-art" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
  </section>
  <p v-if="!workspace.loading && !workspace.works.length" class="quiet">
    已有分章文本？在 <code>{{ workspace.health.workspace_root || 'works/' }}</code> 下新建书名目录，按
    <code>1_origin.txt</code>、<code>1_translated.txt</code> 存放原文和译文，然后
    <button class="inline" @click="refreshWorks">刷新作品列表</button>。
  </p>
  <WorkManager v-if="managed" :work="managed" @close="managed = null" @changed="afterChange" />
</template>

<style scoped>
.book-cover {
  flex: none;
  width: clamp(44px, 6vw, 58px);
  aspect-ratio: 2 / 3;
  overflow: hidden;
  border-radius: 3px 6px 6px 3px;
  background: var(--lift);
  box-shadow: 0 2px 7px #0003;
}
.book-cover:hover {
  outline: 2px solid var(--accent);
}
.book-cover img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
</style>
