<script setup>
import { reviewModes } from '../storyReview'
import TaskModel from './TaskModel.vue'

const mode = defineModel({ type: String, required: true })
defineProps({
  standalone: Boolean,
  groups: Array,
  review: Object,
  disabled: Boolean,
  refreshing: String,
})
defineEmits(['refresh'])
</script>

<template>
  <div class="stack tight">
    <label class="row tight">
      审核模式
      <select class="flex" aria-label="审核模式" v-model="mode" :disabled="disabled">
        <option v-if="!standalone" value="manual">{{ reviewModes.manual }}</option>
        <option value="smart">{{ reviewModes.smart }}</option>
        <option value="full">{{ reviewModes.full }}</option>
      </select>
    </label>
    <template v-if="mode !== 'manual'">
      <small :class="{ warn: mode === 'full' }">{{
        mode === 'smart'
          ? '仅在原句能直接印证时通过，表述不同或存疑时留给人工。'
          : '允许 AI 通过改写的概括，误判风险更高。状态变化和存疑记录仍交给人工。'
      }}</small>
      <TaskModel
        kind="review"
        :model-value="review.choice"
        :groups="groups"
        :disabled="disabled"
        :refreshing-id="refreshing"
        @refresh="$emit('refresh', $event)"
        @update:model-value="review.select"
      />
    </template>
  </div>
</template>
