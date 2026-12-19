<script setup>
import { computed, ref, watch, nextTick, onMounted, onUnmounted } from 'vue'
import {
  BookOpen,
  FolderCog,
  BookA,
  Library,
  PanelLeft,
  Settings,
  FilePlus2,
  NotebookPen,
  ExternalLink,
  LogOut,
  Sun,
  Moon,
  X,
  CheckCircle2,
  CircleAlert,
  PenLine,
  Languages,
  ChevronRight,
} from '@lucide/vue'
import { notices, dismiss, workspace, refreshWorks, request, report, usePreference } from './api'
import { bookRoute } from './book'
import { useRoute } from 'vue-router'
import WorkManager from './components/WorkManager.vue'
import JobLog from './components/JobLog.vue'

const route = useRoute()
const work = computed(() => route.params.work)
const managed = ref(null)
const activeWork = computed(() => workspace.works.find((item) => item.name === work.value))
const readerCover = computed(() => (route.name === 'reader' ? activeWork.value?.cover_url : null))
const drawer = ref(false)
const openNav = ref(null)
const closeNav = ref(null)
const wide = window.matchMedia('(min-width: 961px)')
function syncDrawer() {
  if (wide.matches) drawer.value = false
}
watch(drawer, (visible) => {
  if (!wide.matches) nextTick(() => (visible ? closeNav : openNav).value?.focus({ preventScroll: true }))
})
const light = usePreference('light', false)
watch(light, (v) => (document.documentElement.dataset.theme = v ? 'light' : 'dark'), { immediate: true })
watch(
  () => route.fullPath,
  () => {
    drawer.value = false
  },
)
function closeMenu(e) {
  if (e.key === 'Escape') drawer.value = false
}
onMounted(() => {
  refreshWorks()
  request('/api/health')
    .then((data) => {
      workspace.health = data
    })
    .catch(report)
  request('/api/tools')
    .then((data) => {
      workspace.tools = data.tools
    })
    .catch(report)
  wide.addEventListener('change', syncDrawer)
  window.addEventListener('keydown', closeMenu)
})
onUnmounted(() => {
  wide.removeEventListener('change', syncDrawer)
  window.removeEventListener('keydown', closeMenu)
})
const tabs = [
  ['reader', Languages, '中英对照'],
  ['glossary', BookA, '术语库'],
  ['edit', PenLine, '编辑'],
]
</script>
<template>
  <a class="skip" href="#content" @click.prevent="$refs.content.focus()">跳至正文</a>
  <div v-if="drawer" class="backdrop" @click="drawer = false"></div>
  <aside aria-label="工作台导航" id="sidebar" class="sidebar" :class="{ open: drawer }">
    <div class="brand row">
      <RouterLink to="/overview" class="row"
        ><span class="logo"><BookOpen :size="22" /></span>NovelKit</RouterLink
      >
      <button
        ref="closeNav"
        class="mobile-only icon ghost"
        aria-label="关闭导航"
        @click="drawer = false"
      >
        <X />
      </button>
    </div>
    <nav class="side-nav" aria-label="主导航" @click="drawer = false">
      <RouterLink to="/overview"><Library />作品概览</RouterLink>
      <RouterLink to="/global-glossary"><BookA />全局术语库</RouterLink>
      <RouterLink to="/styles"><NotebookPen />文风参考库</RouterLink>
      <RouterLink to="/import"><FilePlus2 />导入 EPUB</RouterLink>
      <div class="section-label">
        作品 <span>{{ workspace.works.length }}</span>
      </div>
      <p v-if="!workspace.works.length" class="quiet">
        {{ workspace.loading ? '正在加载…' : '尚未导入作品' }}
      </p>
      <RouterLink
        v-for="item in workspace.works"
        :key="item.name"
        :class="{ selected: work === item.name }"
        :to="bookRoute(item.name)"
        :title="item.name"
      >
        <BookOpen /><span class="flex truncate">{{ item.name }}</span>
        <small>{{ item.chapters - item.pending }} / {{ item.chapters }}</small>
      </RouterLink>
      <template v-if="workspace.tools.length">
        <div class="section-label">外部工具</div>
        <a
          v-for="tool in workspace.tools"
          :key="tool.id"
          :href="workspace.health.tool_proxy ? '/tools/' + tool.id + '/' : tool.url"
          target="_blank"
          rel="noopener noreferrer"
        >
          <span
            class="dot"
            :class="{ online: tool.reachable }"
            :title="tool.reachable ? '可连接' : '当前无法连接'"
          />
          <span class="truncate flex">{{ tool.label }}</span><ExternalLink :size="14" />
        </a>
      </template>
    </nav>
    <div class="side-nav bottom">
      <RouterLink to="/settings"><Settings />设置</RouterLink>
      <a v-if="workspace.health.auth_required" href="/logout"><LogOut />退出登录</a>
    </div>
  </aside>
  <div class="stage" :inert="drawer">
    <header class="topbar">
      <div class="row tight flex truncate">
        <button
          class="mobile-only ghost icon"
          ref="openNav"
          aria-label="打开导航"
          aria-controls="sidebar"
          :aria-expanded="drawer"
          @click="drawer = true"
        >
          <PanelLeft />
        </button>
        <RouterLink class="breadcrumb" to="/overview">{{
          work ? '作品概览' : '工作台'
        }}</RouterLink><ChevronRight class="breadcrumb" :size="15" />
        <RouterLink
          v-if="readerCover"
          class="reader-cover"
          :to="bookRoute(work, 'cover')"
          title="总结与封面"
        >
          <img :src="readerCover" :alt="'《' + work + '》封面'" />
        </RouterLink>
        <strong class="truncate">{{ work || route.meta.title }}</strong>
      </div>
      <nav v-if="work" class="work-tabs" aria-label="作品功能">
        <RouterLink
          v-for="[view, icon, label] in tabs"
          :key="view"
          :to="bookRoute(work, view, route.params.num)"
        >
          <component :is="icon" />{{ label }}
        </RouterLink>
        <button
          class="ghost"
          aria-haspopup="dialog"
          :disabled="!activeWork"
          :class="{ 'router-link-active': ['analysis', 'options', 'cover'].includes(route.name) }"
          @click="managed = activeWork"
        >
          <FolderCog />作品管理
        </button>
      </nav>
      <div class="row tight">
        <JobLog />
        <button class="ghost icon" :aria-label="light ? '切换深色' : '切换浅色'" @click="light = !light">
          <Moon v-if="light" /><Sun v-else />
        </button>
      </div>
    </header>
    <main id="content" ref="content" tabindex="-1" :class="{ reading: route.name === 'reader' }">
      <div v-if="workspace.error" class="alert row" role="alert">
        {{ workspace.error }}<button @click="refreshWorks">重新加载作品</button>
      </div>
      <RouterView v-slot="{ Component, route: active }"
        ><component :is="Component" :key="active.fullPath"
      /></RouterView>
    </main>
  </div>
  <WorkManager v-if="managed" :work="managed" @close="managed = null" />
  <div class="notices" aria-live="polite" :inert="drawer">
    <button
      v-for="item in notices"
      :key="item.id"
      :class="['notice', item.type]"
      @click="dismiss(item.id)"
    >
      <CircleAlert v-if="item.type === 'error'" /><CheckCircle2 v-else />{{ item.message }}<X />
    </button>
  </div>
</template>

<style scoped>
.reader-cover {
  flex: none;
}
.reader-cover img {
  display: block;
  width: 26px;
  height: 39px;
  object-fit: cover;
  border-radius: 2px 4px 4px 2px;
}
</style>
