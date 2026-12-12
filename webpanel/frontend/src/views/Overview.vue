<script setup>
import { computed, ref } from 'vue'
import {
  Plus,
  ArrowUpRight,
  ArrowRight,
  Search,
  Library,
  CheckCheck,
  Hourglass,
  BookOpen,
  RefreshCw,
  BookA,
  PenLine,
} from '@lucide/vue'
import { workspace, refreshWorks } from '../api'
import { bookRoute, chapterTitle, percent } from '../book'
import LoadingState from '../components/LoadingState.vue'
const query = ref('')
const works = computed(() =>
  workspace.works.filter((w) => w.name.toLowerCase().includes(query.value.trim().toLowerCase())),
)
const totals = computed(() =>
  workspace.works.reduce((t, w) => ({ all: t.all + w.chapters, pending: t.pending + w.pending }), {
    all: 0,
    pending: 0,
  }),
)
const stats = computed(() => [
  { icon: Library, label: '全部作品', value: workspace.works.length, unit: '部' },
  { icon: CheckCheck, label: '已译章节', value: totals.value.all - totals.value.pending, unit: '章' },
  { icon: Hourglass, label: '待翻译', value: totals.value.pending, unit: '章' },
])
</script>
<template>
  <div class="row between wrap title-row">
    <div>
      <p class="eyebrow">LIBRARY</p>
      <h1>作品概览</h1>
    </div>
    <RouterLink class="button primary" to="/import"><Plus />导入 EPUB</RouterLink>
  </div>
  <LoadingState v-if="workspace.loading && !workspace.works.length" />
  <template v-else-if="workspace.works.length">
    <div class="stats card">
      <div class="row" v-for="s in stats" :key="s.label">
        <span class="stat-icon"><component :is="s.icon" :size="21" /></span>
        <div>
          <p class="muted">{{ s.label }}</p>
          <b>{{ s.value.toLocaleString() }}</b><small> {{ s.unit }}</small>
        </div>
      </div>
    </div>
    <div class="row between wrap list-title">
      <h2>我的作品</h2>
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
      <article class="card work" v-for="(w, i) in works" :key="w.name">
        <div class="row">
          <div class="book" :class="'cover-' + (i % 4)" aria-hidden="true"><BookOpen :size="21" /></div>
          <div class="flex">
            <RouterLink class="book-title" :to="bookRoute(w.name)">{{ w.name }}</RouterLink>
            <p class="muted">{{ w.chapters }} 章 · {{ w.glossaries }} 份章节术语表</p>
          </div>
          <RouterLink class="icon ghost" :aria-label="'打开' + w.name" :to="bookRoute(w.name)"
            ><ArrowUpRight
          /></RouterLink>
        </div>
        <div>
          <div class="row between">
            <span>已译 {{ w.chapters - w.pending }} / {{ w.chapters }} 章</span
            ><strong class="accent">{{ percent(w) }}%</strong>
          </div>
          <progress :value="percent(w)" max="100" :aria-label="w.name + '翻译进度'" />
        </div>
        <div class="row wrap tight">
          <RouterLink
            v-if="w.next_pending != null"
            class="text-link"
            :to="bookRoute(w.name, 'reader', w.next_pending)"
            >待译 · {{ chapterTitle(w.next_pending) }}<ArrowRight
          /></RouterLink>
          <RouterLink v-else class="text-link" :to="bookRoute(w.name, w.chapters ? 'reader' : 'edit')"
            >{{ w.chapters ? '继续阅读' : '添加章节' }}<ArrowRight
          /></RouterLink>
          <span class="flex" />
          <RouterLink class="ghost small button" :to="bookRoute(w.name, 'glossary')"
            ><BookA />术语库
            <small v-if="w.conflicts" class="warn">{{ w.conflicts }} 条记录</small></RouterLink
          >
          <RouterLink class="ghost small button" :to="bookRoute(w.name, 'edit')"
            ><PenLine />编辑</RouterLink
          >
        </div>
      </article>
    </div>
    <div v-else class="empty">没有找到匹配的作品<button @click="query = ''">清空搜索</button></div>
  </template>
  <section v-else-if="!workspace.error" class="card welcome">
    <div>
      <span class="eyebrow">NOVELKIT</span>
      <h2>导入第一部中文小说</h2>
      <p>先预览 EPUB，选好要导入的章节。阅读和手工校稿无需密钥，准备让 AI 翻译时再配置模型。</p>
      <div class="row wrap">
        <RouterLink class="button primary" to="/import">选择 EPUB <ArrowRight /></RouterLink>
        <RouterLink class="button" to="/settings">配置模型</RouterLink>
      </div>
    </div>
    <div class="books-art" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
  </section>
  <p v-if="!workspace.loading && !workspace.works.length" class="quiet">
    已有分章文本？在 <code>{{ workspace.health.workspace_root || 'works/' }}</code> 下新建书名目录，按
    <code>1_origin.txt</code>、<code>1_translated.txt</code> 存放原文和译文，然后
    <button class="inline" @click="refreshWorks">刷新作品列表</button>。
  </p>
</template>
