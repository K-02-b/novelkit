<script setup>
import { chapterTitle } from '../book'

defineProps({ records: Array, jumpable: Boolean })
defineEmits(['jump'])
</script>

<template>
  <details v-if="records?.length" class="record-conflict pair">
    <summary>查看冲突记录 · {{ records.length }} 条</summary>
    <div v-for="row in records" :key="row.id" class="stack tight">
      <strong>{{ row.status === 'approved' ? '已确认' : '仍待审核' }} · {{ row.value }}</strong>
      <span>{{ row.quote }}</span>
      <component
        :is="jumpable ? 'button' : 'small'"
        class="source"
        :class="{ inline: jumpable }"
        @click="jumpable && $emit('jump', { number: row.chapter, paragraph: row.paragraph })"
      >
        {{ chapterTitle(row.chapter) }} · 原文第 {{ row.paragraph }} 段
      </component>
    </div>
  </details>
</template>

<style scoped>
.record-conflict {
  overflow-wrap: anywhere;
  font-size: 14px;
}
.record-conflict summary {
  color: var(--accent);
  margin: 0;
}
.record-conflict > div {
  border-top: 1px solid var(--line);
  margin-top: 10px;
  padding-top: 10px;
}
.source {
  align-self: start;
  white-space: normal;
  text-align: left;
}
</style>
