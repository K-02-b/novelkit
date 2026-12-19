<script setup>
defineProps({ selected: Number, mode: String, disabled: Boolean })
defineEmits(['settings', 'batch'])
</script>

<template>
  <div v-if="selected" class="row wrap tight between batch-actions">
    <small v-if="mode === 'manual'" role="status">已选 {{ selected }} 条</small>
    <strong v-else role="status">审核范围 · 已勾选 {{ selected }} 条</strong>
    <button v-if="mode !== 'manual'" class="small" @click="$emit('settings')">返回审核设置</button>
    <div v-else class="row wrap tight">
      <button class="small primary" :disabled="disabled" @click="$emit('batch', 'approve')">
        确认所选
      </button>
      <button class="small" :disabled="disabled" @click="$emit('batch', 'reject')">忽略所选</button>
    </div>
  </div>
</template>
<style scoped>
.batch-actions {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--card);
  border-bottom: 1px solid var(--line);
  padding: 8px 0;
}
</style>
