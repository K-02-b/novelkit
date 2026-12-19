<script setup>
import { ref, nextTick } from 'vue'
import { useRouter, onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { usePreference } from '../api'
import { bookRoute } from '../book'
import StoryMemory from '../components/StoryMemory.vue'

const props = defineProps({ work: { type: String, required: true } })
const router = useRouter()
const memory = ref(null)
const enabled = usePreference('memory.' + props.work, true, { syncTabs: true })
const canLeave = () => memory.value?.canLeave()
onBeforeRouteLeave(canLeave)
onBeforeRouteUpdate(canLeave)

function inspect({ number, paragraph, side }) {
  router.push({
    ...bookRoute(props.work, 'reader', number),
    query: { inspect: 'story', paragraph, side },
  })
}
function top() {
  nextTick(() => window.scrollTo({ top: 0 }))
}
</script>

<template>
  <div class="narrow book-analysis">
    <header class="title-row">
      <div class="eyebrow">{{ work }}</div>
      <h1>全书逐章分析</h1>
    </header>
    <section class="continuity card section">
      <StoryMemory
        ref="memory"
        :open-analysis="!!$route.query.analysis"
        :open-reviews="!!$route.query.review"
        :open-organize="!!$route.query.organize"
        :open-plan="['character', 'term'].includes($route.query.plan) ? $route.query.plan : ''"
        :work="work"
        :memory-enabled="enabled"
        @jump="inspect"
        @analyze="router.replace(bookRoute(work, 'analysis'))"
        @plan="router.replace({ ...bookRoute(work, 'analysis'), query: { plan: $event } })"
        @top="top"
      />
    </section>
  </div>
</template>

<style scoped>
.book-analysis {
  overflow-wrap: anywhere;
}
</style>
