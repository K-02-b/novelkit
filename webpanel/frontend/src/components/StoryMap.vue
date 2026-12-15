<script setup>
import { computed, ref, watch } from 'vue'
import { ArrowLeft, ArrowRight, ArrowLeftRight } from '@lucide/vue'
import { connections, kindLabels } from '../story'
import { chapterTitle } from '../book'

const props = defineProps({ items: Array })
defineEmits(['jump'])
const graph = computed(() => connections(props.items))
const names = computed(() =>
  [...graph.value.keys()].sort((a, b) => graph.value.get(b).length - graph.value.get(a).length),
)
const selected = ref('')
const center = computed(() => (graph.value.has(selected.value) ? selected.value : names.value[0]))
const edges = computed(() => graph.value.get(center.value) || [])
const limit = ref(8)
watch(center, () => {
  limit.value = 8
})
</script>

<template>
  <div v-if="names.length" class="stack tight">
    <div class="row wrap tight between">
      <label class="row tight"
        >中心人物
        <select :value="center" @change="selected = $event.target.value">
          <option v-for="name in names" :key="name" :value="name">
            {{ name }} · {{ graph.get(name).length }}
          </option>
        </select>
      </label>
      <small>{{ names.length }} 个名称 · 点击人物查看其关系</small>
    </div>
    <div class="network">
      <strong class="origin">{{ center }}</strong>
      <ul class="branches">
        <li v-for="{ item, neighbor, outgoing } in edges.slice(0, limit)" :key="item.id">
          <div class="node stack tight">
            <div class="row wrap tight">
              <ArrowLeftRight v-if="item.kind === 'alias'" class="accent" />
              <ArrowRight v-else-if="outgoing" class="accent" />
              <ArrowLeft v-else class="accent" />
              <span class="sr-only">{{ outgoing ? '从中心指向' : '指向中心的人物' }}</span>
              <button class="small" @click="selected = neighbor">{{ neighbor }}</button>
              <small>{{ kindLabels[item.kind] }}</small>
            </div>
            <p>{{ item.value }}</p>
            <button
              class="inline"
              @click="$emit('jump', { number: item.chapter, paragraph: item.paragraph })"
            >
              {{ chapterTitle(item.chapter) }} · 第 {{ item.paragraph }} 段
            </button>
          </div>
        </li>
      </ul>
    </div>
    <button v-if="edges.length > limit" @click="limit += 12">
      更多关系 · 还有 {{ edges.length - limit }} 条
    </button>
  </div>
  <p v-else class="pair muted">当前章号和视角下暂无已确认的关系或别名。</p>
</template>

<style scoped>
label {
  white-space: nowrap;
}
select {
  max-width: min(50vw, 300px);
  width: auto;
}
.network {
  --span: clamp(13px, 3vw, 26px);
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 3fr);
  align-items: center;
}
.origin {
  background: var(--active);
  color: var(--accent);
  padding: 12px 5px;
  border-radius: 8px;
  position: relative;
  text-align: center;
}
.branches {
  padding: 0 0 0 var(--span);
  list-style: none;
}
li {
  position: relative;
  padding: 5px 0 5px var(--span);
}
.origin::after,
li::after,
li::before {
  position: absolute;
  content: '';
  left: 0;
  top: 50%;
  width: var(--span);
  height: 1px;
  background: var(--strong);
}
.origin::after {
  left: 100%;
}
li::before {
  top: 0;
  height: 100%;
  width: 1px;
}
li:first-child::before {
  top: 50%;
  height: 50%;
}
li:last-child::before {
  height: 50%;
}
li:only-child::before {
  display: none;
}
.node {
  background: var(--field);
  border-radius: 10px;
  padding: 10px;
  align-items: flex-start;
  font-size: 13px;
  gap: 5px;
}
.node .row {
  max-width: 100%;
}
.node button {
  white-space: normal;
  max-width: 100%;
}
</style>
