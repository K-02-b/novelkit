<script setup>
import { computed } from 'vue'
import { reviewPolicies, reviewAccess } from '../storyReview'
import TaskModel from './TaskModel.vue'
import ReviewMode from './ReviewMode.vue'

const mode = defineModel({ type: String, required: true })
const props = defineProps({
  standalone: Boolean,
  kind: { type: String, default: 'review' },
  groups: Array,
  review: Object,
  disabled: Boolean,
  refreshing: String,
})
defineEmits(['refresh'])
const planning = computed(() => props.kind.startsWith('plan-review-'))
const planPolicies = {
  smart: 'AI 依据规划和原文引句确认有充分依据、无冲突的建议，疑难项保留待审。',
  full: 'AI 可查阅前后章节、记忆树和术语库，判断是否提前泄露剧情，自动确认、修正规则或忽略。保留人工锁和原文校验。误判风险较高。',
}
</script>

<template>
  <div class="stack tight">
    <ReviewMode v-if="!standalone" v-model="mode" :disabled="disabled" />
    <template v-if="mode !== 'manual'">
      <small :class="{ warn: mode === 'full' }">{{
        (planning ? planPolicies : reviewPolicies)[mode]
      }}</small>
      <small v-if="!planning">{{ reviewAccess }}</small>
      <TaskModel
        :kind="kind"
        :model-value="review.choice"
        :following="review.following"
        :groups="groups"
        :disabled="disabled"
        :refreshing-id="refreshing"
        @refresh="$emit('refresh', $event)"
        @update:model-value="review.select"
        @default="review.select(null)"
      />
    </template>
  </div>
</template>
