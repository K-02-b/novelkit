<script setup>
import { chapterTitle } from '../book'
defineProps({ citations: Array })
defineEmits(['jump'])
</script>

<template>
  <details v-if="citations?.length" class="pair">
    <summary>补充证据 · {{ citations.length }} 处</summary>
    <div class="stack">
      <div v-for="(ref, index) in citations" :key="index" class="stack tight">
        <p>{{ ref.quote }}</p>
        <button
          type="button"
          class="inline"
          @click="$emit('jump', { number: ref.chapter, paragraph: ref.paragraph })"
        >
          {{ chapterTitle(ref.chapter) }} · 原文第 {{ ref.paragraph }} 段
        </button>
      </div>
    </div>
  </details>
</template>

<style scoped>
.inline {
  align-self: start;
  white-space: normal;
  text-align: left;
  font-size: 13px;
}
</style>
