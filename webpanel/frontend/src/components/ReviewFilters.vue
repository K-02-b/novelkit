<script setup>
defineProps({ story: Boolean, placeholder: String, disabled: Boolean })
const status = defineModel('status', { type: String, required: true })
const query = defineModel('query', { type: String, required: true })
</script>

<template>
  <div class="row tight">
    <select v-model="status" :aria-label="story ? '审核状态' : '规划状态'" :disabled="disabled">
      <option value="pending">待审核</option>
      <option value="manual">需人工复核</option>
      <option value="approved">已确认</option>
      <option value="rejected">已忽略</option>
      <option value="">全部状态</option>
    </select>
    <input
      class="flex"
      type="search"
      :aria-label="story ? '搜索剧情记忆' : '搜索规划'"
      v-model="query"
      :placeholder="placeholder"
      :disabled="disabled"
    />
  </div>
</template>
