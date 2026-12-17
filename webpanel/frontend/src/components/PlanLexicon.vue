<script setup>
import { ref } from 'vue'
import { chapterTitle } from '../book'

defineProps({ item: Object })
const limit = ref(10)
</script>

<template>
  <details
    v-if="item.entries?.length || item.conflicts?.length"
    :open="item.entries?.length === 1 || !!item.blocked"
  >
    <summary>现有术语库 · {{ item.entries.length }} 条</summary>
    <div class="stack tight">
      <div v-for="(row, i) in item.entries.slice(0, limit)" :key="i" class="stack tight pair">
        <small>
          {{ { global: '全局术语库', work: '作品术语库' }[row.source] || chapterTitle(row.chapter) }}
          · {{ row.context || '固定译名' }} · {{ row.locked ? '人工锁定' : '自动提取' }}
        </small>
        <span lang="en" class="en">{{ row.translation }}</span>
      </div>
      <button type="button" v-if="item.entries.length > limit" class="small" @click="limit += 10">
        查看更多译名
      </button>
      <small v-for="(conflict, i) of item.conflicts" :key="i">
        {{ chapterTitle(conflict.chapter) }} · {{ conflict.context || '固定译名' }} 曾有冲突
        {{ conflict.old }} / {{ conflict.new }}
      </small>
    </div>
  </details>
</template>
