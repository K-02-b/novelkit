<script setup>
import { ref, nextTick, defineAsyncComponent } from 'vue'
import { useRouter, useRoute, onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { usePreference } from '../api'
import { inspectStory, storyVisit } from '../storyVisit'
import { analysisRoute, analysisView, sections, collections, queues } from '../workSections'
import { planningNames } from '../planning'
import StoryMemory from '../components/StoryMemory.vue'
import BookProofread from '../components/BookProofread.vue'
import BookMemory from '../components/BookMemory.vue'

const TranslationPlanning = defineAsyncComponent(() => import('../components/TranslationPlanning.vue'))
const props = defineProps({ work: { type: String, required: true } })
const router = useRouter()
const route = useRoute()
// The app keys work pages by full path, including the section, so leaving
// any editor runs its guard and a different queue never inherits checked IDs.
const [section, tab] = analysisView(route.query)
const planning = ['character', 'term'].includes(tab)
const review = section === 'queue'
const current = ref(null)
const enabled = usePreference('memory.' + props.work, true, { syncTabs: true })
const planKind = usePreference('story.planKind', 'character', {
  scope: () => props.work,
  choices: ['character', 'term'],
})
if (section === 'plan') planKind.value = tab
const canLeave = () => current.value?.canLeave?.()
onBeforeRouteLeave(canLeave)
onBeforeRouteUpdate(canLeave)

const { storyState } = storyVisit(router)
function top() {
  nextTick(() => window.scrollTo({ top: 0 }))
}
function go(next, target) {
  if (next === section && (!target || target === tab)) return
  if (next === 'plan' && !target) target = planning ? tab : planKind.value
  if (next === 'queue' && !target && planning) target = tab
  return router.push(analysisRoute(props.work, next, target))
}
async function selectCollection(select) {
  if (await go('memory', select.value)) select.value = tab
}
function jump(point) {
  if (point.planState) point.storyState = { view: 'plan', planState: point.planState }
  inspectStory(router, props.work, point)
}
</script>

<template>
  <div class="narrow book-analysis">
    <header class="title-row">
      <div class="eyebrow">{{ work }}</div>
      <h1>{{ section === 'analysis' ? '全书逐章分析' : sections[section] }}</h1>
    </header>
    <section class="continuity card section stack">
      <nav class="segments continuity-tabs" aria-label="分析与记忆">
        <button
          v-for="(label, key) of sections"
          :key="key"
          :aria-pressed="section === key"
          @click="go(key)"
        >
          {{ label }}
        </button>
      </nav>
      <label v-if="section === 'memory'" class="row tight">
        查看
        <select
          class="flex"
          aria-label="记忆管理功能"
          :value="tab"
          @change="selectCollection($event.target)"
        >
          <option v-for="(label, key) of collections" :key="key" :value="key">{{ label }}</option>
        </select>
      </label>
      <nav v-if="review || planning" class="subtabs" :aria-label="review ? '审核对象' : '规划类型'">
        <button
          v-for="(label, key) of review ? queues : planningNames"
          :key="key"
          :aria-pressed="tab === key"
          @click="go(section, key)"
        >
          {{ label }}
        </button>
      </nav>
      <BookProofread v-if="tab === 'proofread'" :work="work" @top="top" />
      <BookMemory
        v-else-if="tab === 'cards'"
        ref="current"
        :work="work"
        :selected="[]"
        :memory-enabled="enabled"
        :restore="storyState"
        @jump="jump"
        @top="top"
      />
      <TranslationPlanning
        v-else-if="planning"
        ref="current"
        :work="work"
        :kind="tab"
        :review="review"
        :restore="storyState?.planState"
        :memory-enabled="enabled"
        @review="go('queue', tab)"
        @jump="jump"
        @top="top"
      />
      <StoryMemory
        v-else
        ref="current"
        :initial-view="review ? 'queue' : tab"
        :open-reviews="!!route.query.review"
        :open-organize="!!route.query.organize"
        :work="work"
        :memory-enabled="enabled"
        :restore="storyState"
        @queue="go('queue', 'story')"
        @jump="jump"
        @top="top"
      />
    </section>
  </div>
</template>

<style scoped>
.book-analysis {
  overflow-wrap: anywhere;
}
.subtabs {
  display: flex;
  border-bottom: 1px solid var(--line);
}
.subtabs button {
  flex: 1;
  min-width: 0;
  padding: 6px 2px 10px;
  border: 0;
  border-radius: 0;
  border-bottom: 2px solid transparent;
  color: var(--muted);
  background: transparent;
}
.subtabs button:hover,
.subtabs button[aria-pressed='true'] {
  color: var(--accent);
  background: transparent;
  border-color: currentColor;
}
@media (max-width: 400px) {
  .book-analysis .section {
    padding: 12px;
    gap: 14px;
  }
  .subtabs button {
    font-size: 13px;
  }
}
</style>
