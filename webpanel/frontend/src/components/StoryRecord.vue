<script setup>
import StoryEvidence from './StoryEvidence.vue'
import StoryConflict from './StoryConflict.vue'
import { chapterTitle } from '../book'
import { kindLabels, operations } from '../story'
import { reviewDecisions } from '../storyReview'
import StoryHistory from './StoryHistory.vue'
defineProps({
  item: Object,
  target: Object,
  versions: Array,
  bounded: Boolean,
  busy: Boolean,
  batch: Boolean,
})
defineEmits(['jump', 'edit', 'change', 'inspect'])
</script>

<template>
  <article class="entry stack" :data-story-id="item.id">
    <div class="row wrap between tight">
      <div class="row tight wrap">
        <slot />
        <span class="badge">{{ kindLabels[item.kind] }}</span>
        <span v-if="item.recheck_draft && item.status === 'pending'" class="badge">增量复核</span>
        <span v-if="item.operation && item.operation !== 'create'" class="badge">{{
          operations[item.operation]
        }}</span>
        <strong>{{ item.subject || '本书' }}{{ item.object ? ' → ' + item.object : '' }}</strong>
      </div>
      <span v-if="item.stale" class="warn">依据有变 · 已停用</span>
      <small v-else :class="{ accent: item.status === 'approved' }">{{
        { approved: '已确认', pending: '待审核', rejected: '已忽略' }[item.status]
      }}</small>
    </div>
    <p v-if="item.topic" class="tip">主题 · {{ item.topic }}</p>
    <p>{{ item.value }}</p>
    <div v-if="!bounded && item.review" class="stack tight">
      <small
        ><strong :class="{ warn: item.review.decision === 'pending' }">{{
          reviewDecisions[item.review.decision]
        }}</strong>
        · {{ item.review.model }}</small
      >
      <span>{{ item.review.reason }}</span>
      <StoryConflict :records="item.review.conflicts" jumpable @jump="$emit('jump', $event)" />
    </div>
    <p v-if="!bounded && target && item.operation !== 'merge'" class="tip">
      上版 · {{ chapterTitle(target.revealed) }} · {{ target.value }}
    </p>
    <p class="tip">
      {{ chapterTitle(item.revealed)
      }}{{ item.until == null ? '起' : ' 至 ' + chapterTitle(item.until) }} ·
      {{ item.known_by.length ? '仅限 ' + item.known_by.join('、') + ' 视角' : '不限视角' }}
      <span v-if="item.known_from != null"> · 角色从{{ chapterTitle(item.known_from) }}获知</span>
    </p>
    <div v-if="item.kind === 'preference'" class="stack pair tight">
      <div class="en">
        <del>{{ item.before }}</del> → <span class="accent">{{ item.after || '删去' }}</span>
      </div>
      <p class="tip">{{ item.quote }}</p>
      <div class="row wrap tight">
        <button
          class="inline"
          v-for="sample in item.samples"
          :key="sample.chapter + '-' + sample.paragraph"
          @click="$emit('jump', { number: sample.chapter, paragraph: sample.paragraph, side: 'en' })"
        >
          {{ chapterTitle(sample.chapter) }} · 译文第 {{ sample.paragraph }} 段
        </button>
      </div>
    </div>
    <div v-else class="pair stack tight">
      <p>{{ item.quote }}</p>
      <div>
        <button
          class="inline"
          @click="$emit('jump', { number: item.chapter, paragraph: item.paragraph })"
        >
          {{ chapterTitle(item.chapter) }} · 原文第 {{ item.paragraph }} 段
        </button>
      </div>
    </div>
    <StoryEvidence :citations="item.citations" @jump="$emit('jump', $event)" />
    <details v-if="item.corroborates" class="pair">
      <summary>
        前文线索 · {{ chapterTitle(item.corroborates.chapter) }} 提及，{{ chapterTitle(item.chapter) }}
        证实
      </summary>
      <p>{{ item.corroborates.quote }}</p>
      <button
        class="inline"
        @click="
          $emit('jump', { number: item.corroborates.chapter, paragraph: item.corroborates.paragraph })
        "
      >
        {{ chapterTitle(item.corroborates.chapter) }} · 原文第 {{ item.corroborates.paragraph }} 段
      </button>
    </details>
    <StoryHistory
      v-if="!bounded && (versions?.length > 1 || item.revisions?.length)"
      :item="item"
      :versions="versions"
      @jump="$emit('jump', $event)"
      @inspect="$emit('inspect', $event)"
    />
    <div v-if="!batch" class="row wrap between tight">
      <button
        v-if="item.status === 'rejected'"
        class="small"
        :disabled="busy"
        @click="$emit('change', 'restore', [item.id])"
      >
        移回待审核
      </button>
      <button
        v-else-if="item.stale && item.kind === 'preference'"
        class="small"
        :disabled="busy"
        @click="$emit('change', 'reject', [item.id])"
      >
        忽略失效偏好
      </button>
      <template v-else-if="item.status === 'pending'">
        <div class="draft-actions">
          <button
            v-if="!item.stale"
            class="small primary"
            :disabled="busy"
            @click="$emit('change', 'approve', [item.id])"
          >
            确认使用
          </button>
          <button class="small" :disabled="busy" @click="$emit('edit', item)">
            {{ item.stale ? '重新绑定原文' : '编辑' }}
          </button>
          <button
            class="ghost small danger"
            :disabled="busy"
            @click="$emit('change', 'reject', [item.id])"
          >
            忽略
          </button>
        </div>
        <slot name="review" />
      </template>
      <template v-else>
        <button v-if="item.stale" class="small" :disabled="busy" @click="$emit('edit', item)">
          重新绑定原文
        </button>
        <details class="record-menu">
          <summary>{{ !item.stale ? '管理记录' : '更多操作' }}</summary>
          <div class="row wrap tight">
            <button
              v-if="
                !item.stale &&
                item.kind !== 'preference' &&
                !['archive', 'merge'].includes(item.operation)
              "
              class="small"
              :disabled="busy"
              @click="$emit('edit', { parent: item })"
            >
              新增版本
            </button>
            <button v-if="!item.stale" class="small" :disabled="busy" @click="$emit('edit', item)">
              编辑
            </button>
            <button
              class="ghost small danger"
              :disabled="busy"
              @click="$emit('change', 'reject', [item.id])"
            >
              停用
            </button>
            <slot name="review" />
          </div>
        </details>
      </template>
    </div>
  </article>
</template>
<style scoped>
.draft-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}
.draft-actions button {
  padding-inline: clamp(6px, 2vw, 12px);
  min-height: 36px;
}
.draft-actions .danger {
  margin-inline-start: auto;
}

.record-menu summary {
  color: var(--muted);
  font-size: 13px;
  margin: 0;
}
.record-menu[open] {
  width: 100%;
}
.inline {
  white-space: normal;
  text-align: left;
  font-size: 13px;
}
</style>
