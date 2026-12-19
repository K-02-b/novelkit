<script setup>
import { computed, ref, watch } from 'vue'
import { ChevronRight, Search } from '@lucide/vue'
import { filterTree, kindLabels } from '../story'
import { usePreference } from '../api'
import StoryRecord from './StoryRecord.vue'

const props = defineProps({
  restore: Object,
  work: String,
  tree: { type: Array, required: true },
  byId: Map,
  busy: Boolean,
})
const emit = defineEmits(['change', 'edit', 'jump'])
const query = ref(props.restore?.query ?? '')
const status = usePreference('story.treeStatus', '', {
  scope: () => props.work,
  choices: ['', 'pending', 'approved'],
})
const name = ref(props.restore?.name ?? '')
const kind = ref(props.restore?.kind ?? '')
const selected = ref(props.restore?.selected ?? '')
const names = ref(props.restore?.names ?? 30)
const topics = ref(props.restore?.topics ?? 15)
const version = ref(props.restore?.version ?? '')
function inspect(point) {
  emit('jump', {
    ...point,
    tree: {
      query: query.value,
      name: name.value,
      kind: kind.value,
      selected: selected.value,
      names: names.value,
      topics: topics.value,
      version: version.value,
    },
  })
}
function activeRecord(node) {
  return props.byId.get(node.ids.includes(version.value) ? version.value : node.ids.at(-1))
}

const entries = computed(() => filterTree(props.tree, props.byId, query.value, status.value))
watch([query, status], () => {
  names.value = 30
  name.value = ''
})
watch(name, () => {
  kind.value = ''
})
watch(kind, () => {
  topics.value = 15
  selected.value = ''
})
watch([name, kind, selected], () => {
  version.value = ''
})
</script>

<template>
  <section class="stack story-tree" aria-label="记忆树">
    <div class="row tight tree-filters">
      <label class="search flex">
        <Search />
        <input
          type="search"
          aria-label="搜索记忆树"
          v-model="query"
          placeholder="名称或内容"
          title="搜索名称、事实或原句"
        />
      </label>
      <select aria-label="记忆树状态" v-model="status">
        <option value="">全部状态</option>
        <option value="pending">待审核</option>
        <option value="approved">已确认</option>
      </select>
    </div>
    <p class="tip" v-if="entries.length">
      {{ entries.length }} 个名称 ·
      {{
        status || query.trim() ? '仅显示匹配版本' : '显示全书记录'
      }}，可能包含后文。人物关系可从双方查看。
    </p>
    <p v-else class="pair muted">
      {{ tree.length ? '没有匹配的记忆。' : '暂无剧情记忆，可先从原文提取草稿。' }}
    </p>
    <ul class="roots" v-if="entries.length">
      <li v-for="entry in entries.slice(0, names)" :key="entry.name">
        <button
          class="ghost tree-row"
          :aria-expanded="name === entry.name"
          @click="name = name === entry.name ? '' : entry.name"
        >
          <ChevronRight />
          <strong class="flex">{{ entry.name }}</strong>
          <small>{{ entry.count }} 条</small>
          <span v-if="entry.pending" class="accent badge">待审 {{ entry.pending }}</span>
        </button>
        <ul v-if="name === entry.name" class="branches">
          <li v-for="branch in entry.branches" :key="branch.kind">
            <button
              class="ghost tree-row"
              :aria-expanded="kind === branch.kind"
              @click="kind = kind === branch.kind ? '' : branch.kind"
            >
              <ChevronRight />
              <span class="flex">{{ kindLabels[branch.kind] }}</span>
              <small>{{ branch.nodes.length }} 个主题</small>
            </button>
            <div v-if="kind === branch.kind" class="stack tight topics">
              <div v-for="node in branch.nodes.slice(0, topics)" :key="node.id" class="stack tight">
                <button
                  v-if="branch.nodes.length > 1"
                  class="ghost tree-row topic"
                  :aria-expanded="selected === node.id"
                  @click="selected = selected === node.id ? '' : node.id"
                >
                  <ChevronRight />
                  <span class="flex">{{ node.title }}</span>
                  <small>{{ node.ids.length }} 条</small>
                </button>
                <strong v-else-if="node.title !== kindLabels[branch.kind]" class="only-topic">{{
                  node.title
                }}</strong>
                <StoryRecord
                  v-if="branch.nodes.length === 1 || selected === node.id"
                  :key="activeRecord(node).id"
                  :item="activeRecord(node)"
                  :versions="node.ids.map((id) => byId.get(id))"
                  :target="byId.get(activeRecord(node).target_id)"
                  :busy="busy"
                  @inspect="version = $event"
                  @change="(action, ids) => emit('change', action, ids)"
                  @edit="emit('edit', $event)"
                  @jump="inspect"
                />
              </div>
              <button class="small" v-if="branch.nodes.length > topics" @click="topics += 15">
                更多主题 · 还有 {{ branch.nodes.length - topics }} 个
              </button>
            </div>
          </li>
        </ul>
      </li>
    </ul>
    <button class="small" v-if="entries.length > names" @click="names += 30">
      更多名称 · 还有 {{ entries.length - names }} 个
    </button>
  </section>
</template>

<style scoped>
.story-tree {
  gap: 10px;
  overflow-wrap: anywhere;
}
.tree-filters select {
  flex: none;
  width: auto;
  min-width: 6.75em;
  padding-inline: 8px;
}
.tree-filters .search {
  min-width: 0;
}
ul {
  padding: 0;
  list-style: none;
}
.roots > li {
  border-top: 1px solid var(--line);
}
.tree-row {
  width: 100%;
  text-align: left;
  padding: 10px 7px;
  white-space: normal;
  min-height: 44px;
}
.tree-row small {
  white-space: nowrap;
}
.tree-row[aria-expanded='true'] {
  color: var(--accent);
  background: var(--lift);
}
.tree-row[aria-expanded='true'] svg {
  transform: rotate(90deg);
}
.branches {
  border-left: 1px solid var(--line);
  margin-left: 14px;
  padding-left: 9px;
}
.branches > li {
  position: relative;
}
.branches > li::before {
  content: '';
  position: absolute;
  left: -9px;
  top: 22px;
  width: 9px;
  border-top: 1px solid var(--line);
}
.topics {
  padding: 4px 0 12px 14px;
}
.topic {
  color: var(--text);
  font-size: 13px;
}
.only-topic {
  padding: 6px;
}
@media (max-width: 480px) {
  .topics {
    padding-left: 0;
    margin-left: -18px;
  }
  .topic {
    padding-left: 27px;
  }
}
</style>
