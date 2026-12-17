<script setup>
import { ref, watch } from 'vue'
import { request, workPath, useLoader } from '../api'
import { chapterTitle } from '../book'
import { reviewLocations, reviewLookup } from '../reviewTrace'

const props = defineProps({ work: String, batch: String, trace: Object })
const { busy, error, load } = useLoader()
const opened = ref(false)
const older = ref([])
const cursor = ref(props.trace.before)

// A linked analysis can continue committing new groups while the record is open.
watch(
  () => props.trace.entries[0]?.seq,
  () => {
    older.value = []
    cursor.value = props.trace.before
    error.value = ''
  },
)
function more() {
  const before = cursor.value
  if (!before || busy.value) return
  const params = new URLSearchParams({ batch: props.batch, before })
  load(
    (signal) => request(workPath(props.work, '/review-trace?' + params), { signal }),
    (data) => {
      if (cursor.value !== before) return
      older.value.push(...data.entries)
      cursor.value = data.before
    },
  )
}
</script>

<template>
  <details class="trace" @toggle="opened = $event.target.open">
    <summary>查证记录 · {{ trace.queries }} 项</summary>
    <div v-if="opened" class="stack tight">
      <small>已保存 {{ trace.count }} 组 · 共 {{ trace.attempts }} 次模型请求</small>
      <section v-for="entry of [...trace.entries, ...older]" :key="entry.seq" class="pair stack tight">
        <strong
          >{{ chapterTitle(entry.chapter) }} · 第 {{ entry.index }}/{{ entry.total }} 组 ·
          {{ entry.attempts }} 次请求</strong
        >
        <small v-if="entry.unavailable">本组查证记录无法读取。</small>
        <small v-else-if="!entry.events.length">本组未追加查询。</small>
        <div v-for="(event, i) of entry.events" :key="i">
          <div>{{ reviewLookup(event) }}</div>
          <small v-if="event.locations.length">{{ reviewLocations(event.locations) }}</small>
        </div>
      </section>
      <p v-if="error" class="warn" role="alert">{{ error }}</p>
      <button v-if="cursor" type="button" class="small" :disabled="busy" @click="more">
        {{ busy ? '载入中…' : '更早的查证记录' }}
      </button>
    </div>
  </details>
</template>

<style scoped>
.trace {
  font-size: 13px;
  overflow-wrap: anywhere;
}
.trace summary {
  color: var(--accent);
  margin: 0;
}
.trace[open] > summary {
  margin-bottom: 8px;
}
</style>
