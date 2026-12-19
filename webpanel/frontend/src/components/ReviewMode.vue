<script setup>
import { reviewModes } from '../storyReview'
defineProps({ disabled: Boolean })
const mode = defineModel({ type: String, required: true })
</script>

<template>
  <label class="row tight">
    审核模式
    <select class="flex" aria-label="审核模式" v-model="mode" :disabled="disabled">
      <option v-for="key in ['manual', 'smart', 'full']" :value="key" :key="key">
        {{ reviewModes[key] }}
      </option>
    </select>
  </label>
</template>
