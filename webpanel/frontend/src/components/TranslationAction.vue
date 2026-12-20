<script setup>
import { ChevronDown } from '@lucide/vue'
import { taskLabels } from '../taskModels'

defineProps({ kind: String, choice: Object, primary: Boolean, disabled: Boolean })
defineEmits(['run', 'choose'])
</script>

<template>
  <div class="translation-action">
    <button
      :class="{ primary }"
      :disabled="disabled"
      :aria-haspopup="kind === 'refine' ? 'dialog' : undefined"
      :title="kind === 'refine' ? '可在开始前填写本次精修意见' : undefined"
      @click="$emit('run', kind)"
    >
      <slot />
    </button>
    <button
      class="model-trigger"
      :aria-label="taskLabels[kind] + '模型'"
      aria-haspopup="dialog"
      :title="taskLabels[kind] + '模型 · ' + (choice?.model || '默认（跟随全局）')"
      :disabled="disabled"
      @click="$emit('choose', kind)"
    >
      <span v-if="choice?.model.length > 8" class="model-name"
        ><span class="truncate">{{ choice.model.slice(0, -4) }}</span
        >{{ choice.model.slice(-4) }}</span
      >
      <span v-else class="truncate">{{ choice?.model || '默认' }}</span>
      <ChevronDown />
    </button>
  </div>
</template>
