<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { List, Search, ChevronDown, Check, X } from '@lucide/vue'
import { chapterMatches, chapterTitle, isPending } from '../book'
import { usePreference } from '../api'

const props = defineProps({ work: String, chapters: Array, current: Number })
const emit = defineEmits(['go'])
const modal = ref(null)
const query = ref('')
const filter = usePreference('chapters.filter', 'all', {
  scope: () => props.work,
  choices: ['all', 'pending', 'translated'],
})
const list = ref(null)
const input = ref(null)
const tabs = computed(() => [
  ['all', '全部', props.chapters.length],
  ['pending', '待翻译', props.chapters.filter(isPending).length],
  ['translated', '已翻译', props.chapters.filter((c) => c.has_translated).length],
])
const matches = computed(() => chapterMatches(props.chapters, filter.value, query.value))
const cursor = ref(0)
function select(index) {
  if (!matches.value.length) return
  cursor.value = Math.max(0, Math.min(matches.value.length - 1, index))
  nextTick(() => list.value?.children[cursor.value]?.scrollIntoView({ block: 'nearest' }))
}
function locate() {
  const q = query.value.normalize('NFKC').trim()
  select(matches.value.findIndex((c) => (q ? String(c.num) === q : c.num === props.current)))
}
watch(matches, locate)
function clear() {
  filter.value = 'all'
  query.value = ''
}
function open() {
  query.value = ''
  modal.value.showModal()
  input.value.focus()
  locate()
}
function choose(c) {
  if (!c) return
  modal.value.close()
  if (c.num !== props.current) emit('go', c.num)
}
function key(e) {
  if (e.isComposing) return
  if (e.key === 'Enter') {
    e.preventDefault()
    choose(matches.value[cursor.value])
  } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault()
    select(cursor.value + (e.key === 'ArrowUp' ? -1 : 1))
  }
}
</script>
<template>
  <button
    class="chapter-picker"
    type="button"
    :data-chapter="current"
    :aria-label="'章节目录，当前' + chapterTitle(current)"
    aria-haspopup="dialog"
    @click="open"
  >
    <List /><strong>{{ chapterTitle(current) }}</strong
    ><ChevronDown />
  </button>
  <dialog ref="modal" class="chapter-dialog" aria-labelledby="directory-title">
    <div class="stack section">
      <div class="row between">
        <h2 id="directory-title">章节目录</h2>
        <button class="ghost icon" aria-label="关闭目录" @click="modal.close()"><X /></button>
      </div>
      <label class="search">
        <Search /><input
          ref="input"
          type="search"
          aria-label="查找章节"
          placeholder="输入章号，回车跳转"
          v-model="query"
          @keydown="key"
          autofocus
        />
      </label>
      <div class="row tight chapter-filters">
        <button
          v-for="[id, label, count] of tabs"
          :key="id"
          class="small"
          :aria-pressed="filter === id"
          @click="filter = id"
        >
          {{ label }} {{ count }}
        </button>
      </div>
      <div ref="list" v-if="matches.length" class="directory-list">
        <button
          v-for="(c, i) of matches"
          :key="c.num"
          :aria-current="c.num === current ? 'page' : undefined"
          :class="['ghost', { candidate: i === cursor }]"
          @click="choose(c)"
        >
          <strong>{{ chapterTitle(c.num) }}</strong>
          <Check v-if="c.num === current" aria-label="当前章节" />
          <small class="flex">{{ c.zh_chars.toLocaleString() }} 字</small>
          <span :class="['badge', { positive: c.has_translated }]">{{
            !c.has_origin ? '缺原文' : c.has_translated ? '已翻译' : '待翻译'
          }}</span>
        </button>
      </div>
      <div v-else class="empty">
        <p>没有符合条件的章节</p>
        <button @click="clear">显示全部章节</button>
      </div>
    </div>
  </dialog>
</template>
