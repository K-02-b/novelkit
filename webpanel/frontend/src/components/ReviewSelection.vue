<script setup>
defineProps({
  checked: Number,
  onPage: Number,
  selected: Number,
  total: Number,
  filtered: Boolean,
  disabled: Boolean,
})
defineEmits(['page', 'all', 'clear'])
</script>

<template>
  <div class="row wrap tight between">
    <label class="check">
      <input
        type="checkbox"
        :disabled="disabled || !onPage"
        :checked="!!onPage && checked === onPage"
        :indeterminate="checked > 0 && checked < onPage"
        @change="$emit('page', $event.target.checked)"
      />
      全选当前页
    </label>
    <div class="row wrap tight">
      <button v-if="selected < total" class="small" :disabled="disabled" @click="$emit('all')">
        {{ filtered ? '全选匹配待审' : '全选全部待审' }}
      </button>
      <button v-if="selected" class="small ghost" :disabled="disabled" @click="$emit('clear')">
        清空选择
      </button>
    </div>
  </div>
</template>
