<script setup>
import StoryEvidence from './StoryEvidence.vue'
import { ref } from 'vue'
import { chapterTitle } from '../book'
import { operations } from '../story'

defineProps({ versions: Array, item: Object })
defineEmits(['inspect', 'jump'])
const open = ref(false)
const limit = ref(10)
const actions = {
  ...operations,
  edit: '编辑',
  approve: '确认',
  reject: '忽略或停用',
  restore: '移回待审',
  correct: '修正',
  separate: '独立保留',
  cite: '补充依据',
  undo_revision: '撤销变更',
  unmerge: '撤销合并',
}
const actors = { human: '人工', ai: 'AI', organize: 'AI 整理 · ' }
const statuses = { pending: '待审核', approved: '已确认', rejected: '已忽略' }
</script>

<template>
  <details class="history" @toggle="open = $event.target.open">
    <summary>
      {{ versions ? '版本历史 · ' + versions.length : '修改记录 · ' + item.revisions.length }}
    </summary>
    <div v-if="open" class="stack tight">
      <section
        v-for="record in (versions || [item]).slice(-limit).reverse()"
        :key="record.id"
        class="stack tight"
      >
        <template v-if="versions">
          <strong
            >{{ chapterTitle(record.revealed) }} · {{ operations[record.operation || 'create'] }} ·
            {{ record.stale ? '依据有变' : statuses[record.status] }}</strong
          >
          <p>{{ record.value }}</p>
          <small v-if="record.until != null || record.known_by.length || record.known_from != null">
            {{ record.until == null ? '' : '至' + chapterTitle(record.until) + ' ' }}
            {{ record.known_by.length ? '限' + record.known_by.join('、') + '视角' : '' }}
            {{ record.known_from == null ? '' : '角色从' + chapterTitle(record.known_from) + '获知' }}
          </small>
          <div class="row wrap between tight">
            <button
              class="inline"
              @click="$emit('jump', { number: record.chapter, paragraph: record.paragraph })"
            >
              {{ chapterTitle(record.chapter) }} · 原文第 {{ record.paragraph }} 段
            </button>
            <button class="small" v-if="record.id !== item.id" @click="$emit('inspect', record.id)">
              查看此版本
            </button>
            <small class="accent" v-else>正在查看</small>
          </div>
        </template>
        <details v-if="record.revisions?.length" :open="!versions">
          <summary>操作记录 · {{ record.revisions.length }}</summary>
          <div
            class="log stack tight"
            v-for="(step, index) in record.revisions.slice().reverse()"
            :key="index"
          >
            <small
              >{{ step.at }} UTC · {{ actors[step.actor] || 'AI'
              }}{{ actions[step.action] || step.action
              }}<span v-if="step.action !== 'create'">
                · 原为{{ statuses[step.before.status] }}</span
              ></small
            >
            <template v-if="step.before.value">
              <p>修改前 · {{ step.before.value }}</p>
              <small>{{ chapterTitle(step.before.revealed) }}起 · {{ step.before.quote }}</small>
              <button
                v-if="step.before.kind !== 'preference'"
                class="inline"
                @click="$emit('jump', { number: step.before.chapter, paragraph: step.before.paragraph })"
              >
                {{ chapterTitle(step.before.chapter) }} · 原文第 {{ step.before.paragraph }} 段
              </button>
              <StoryEvidence :citations="step.before.citations" @jump="$emit('jump', $event)" />
            </template>
          </div>
        </details>
      </section>
      <button class="small" v-if="versions?.length > limit" @click="limit += 10">
        较早的版本 · 还有 {{ versions.length - limit }} 条
      </button>
    </div>
  </details>
</template>

<style scoped>
.history {
  overflow-wrap: anywhere;
  font-size: 13px;
}
.history summary {
  color: var(--muted);
  margin: 0;
}
.history[open] > summary {
  color: var(--accent);
}
.history section {
  border-left: 2px solid var(--line);
  padding: 5px 0 5px 12px;
}
.log {
  margin-top: 6px;
  padding: 8px 0;
  border-top: 1px solid var(--line);
}
.inline {
  white-space: normal;
  text-align: left;
}
</style>
