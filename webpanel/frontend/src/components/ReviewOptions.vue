<script setup>
import { reviewModes, reviewPolicies, reviewAccess } from '../storyReview'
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
      <small :class="{ warn: mode === 'full' }">{{ reviewPolicies[mode] }}</small>
      <small>{{ reviewAccess }}</small>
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
