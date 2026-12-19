<script setup>
import { nextTick, ref, shallowRef } from 'vue'
import { X } from '@lucide/vue'
import BookMemory from './BookMemory.vue'
import StoryMemory from './StoryMemory.vue'
import ChapterReview from './ChapterReview.vue'
import RecallPreview from './RecallPreview.vue'

const props = defineProps({ work: String, chapter: Object, selected: Array, memoryEnabled: Boolean })
const emit = defineEmits(['jump', 'saved'])
const dialog = ref(null)
const tab = ref('')
const term = ref('')
const section = ref(null)
const body = ref(null)

const storyState = shallowRef()
function open(where, name = '', restore) {
  storyState.value = restore
  term.value = name
  tab.value = where
  if (!dialog.value.open) dialog.value.showModal()
  top()
}
function top() {
  nextTick(() => body.value?.scrollTo({ top: 0 }))
}
function change(next) {
  if (tab.value === next || section.value?.canLeave?.() === false) return
  term.value = ''
  storyState.value = undefined
  tab.value = next
  top()
}
function close() {
  if (section.value?.canLeave?.() === false) return false
  tab.value = ''
  dialog.value.close()
  return true
}
function jump(point) {
  const current = tab.value
  if (close()) emit('jump', { tab: current, ...point })
}
function saved(changed) {
  if (tab.value === 'review') close()
  emit('saved', changed)
}
defineExpose({ open })
</script>

<template>
  <dialog ref="dialog" class="continuity" aria-labelledby="continuity-title" @cancel.prevent="close">
    <div class="continuity-head stack">
      <div class="row between">
        <h2 id="continuity-title">
          记忆与校对 <small>第 {{ chapter.num }} 章</small>
        </h2>
        <button class="icon ghost" aria-label="关闭记忆与校对" @click="close"><X /></button>
      </div>
      <div class="segments continuity-tabs">
        <button
          v-for="(label, key) of {
            memory: '本书记忆',
            story: '剧情记忆',
            recall: '检索预览',
            review: '校对',
          }"
          :key="key"
          :aria-pressed="tab === key"
          @click="change(key)"
        >
          {{ label }}
          <span v-if="key === 'review' && chapter.insights?.issues.length" class="warn">{{
            chapter.insights.issues.length
          }}</span>
        </button>
      </div>
    </div>
    <div ref="body" class="continuity-body">
      <BookMemory
        v-if="tab === 'memory'"
        ref="section"
        v-bind="props"
        :term="term"
        @jump="jump"
        @saved="saved"
        @top="top"
      />
      <StoryMemory
        v-else-if="tab === 'story'"
        ref="section"
        :work="work"
        :chapter="chapter"
        :memory-enabled="memoryEnabled"
        :restore="storyState"
        @jump="jump"
        @saved="saved"
        @top="top"
      />
      <RecallPreview
        v-else-if="tab === 'recall'"
        ref="section"
        v-bind="props"
        :term="term"
        @jump="jump"
        @create="open('memory', $event)"
      />
      <ChapterReview
        v-else-if="tab === 'review'"
        ref="section"
        :work="work"
        :chapter="chapter"
        @jump="jump"
        @saved="saved"
        @top="top"
      />
    </div>
  </dialog>
</template>
<style>
dialog.continuity {
  width: min(740px, 95vw);
  max-height: min(880px, 94dvh);
  --space: clamp(14px, 2vw, 24px);
}
.continuity[open] {
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.continuity-head {
  padding: 16px var(--space) 12px;
  gap: 10px;
  border-bottom: 1px solid var(--line);
}
.continuity-head h2 small {
  margin-left: 6px;
  font-weight: 400;
}
.continuity-tabs {
  display: flex;
  align-self: stretch;
}
.continuity-tabs button {
  flex: 1 1 auto;
  min-height: 36px;
  white-space: nowrap;
}
.continuity-body {
  padding: var(--space);
  overflow: auto;
  overscroll-behavior: contain;
  overflow-wrap: anywhere;
}
.continuity .entry {
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 14px;
  gap: 9px;
  min-width: 0;
}
.continuity .entry .en {
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 17px;
  line-height: 1.55;
  color: var(--ink);
}
.continuity .pair {
  background: var(--field);
  padding: 12px;
  border-radius: 8px;
  white-space: pre-wrap;
}
.continuity :is(p, small, li, summary) {
  line-height: 1.6;
}
.continuity .info {
  background: var(--active);
  color: var(--accent);
  border-radius: 10px;
  padding: 11px 14px;
  font-size: 14px;
}
.continuity .alert {
  white-space: pre-line;
}
.continuity .fields {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.continuity .fields > * {
  min-width: 0;
}
.continuity .info + .entry {
  margin-top: 0;
}
.continuity summary {
  cursor: pointer;
  color: var(--text);
}
.continuity summary + * {
  margin-top: 10px;
}
.continuity .tip {
  color: var(--muted);
  font-size: 13px;
}
.continuity .result-count {
  font-variant-numeric: tabular-nums;
}
@media (max-width: 550px) {
  .continuity .fields {
    grid-template-columns: 1fr;
  }
  .continuity .entry {
    padding: 11px;
  }
  .continuity-body {
    padding-top: 14px;
  }
  .continuity .continuity-tabs button {
    font-size: 13px;
    gap: 2px;
    padding-inline: 1px;
  }
  .continuity .row.wrap {
    gap: 8px;
  }
  .continuity .row.wrap > .flex {
    flex-basis: 160px;
  }
}
@media (max-width: 360px) {
  .continuity .continuity-tabs button {
    font-size: 12px;
  }
}
</style>
