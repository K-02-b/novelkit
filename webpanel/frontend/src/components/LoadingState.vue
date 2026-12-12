<script setup>
import { LoaderCircle, CircleAlert } from '@lucide/vue'
defineProps({ error: String, message: { type: String, default: '正在载入…' } })
defineEmits(['retry'])
</script>

<template>
  <div class="empty" :role="error ? 'alert' : 'status'">
    <template v-if="error">
      <CircleAlert class="warn" :size="28" />
      <p>{{ error }}</p>
      <button @click="$emit('retry')">重试</button>
    </template>
    <template v-else><LoaderCircle class="spin" :size="25" />{{ message }}</template>
  </div>
</template>
