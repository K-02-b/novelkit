<script setup>
import { computed } from 'vue'
import { splitTags } from '../styleRefs'
const value = defineModel({ type: String, required: true })
const props = defineProps({
  tags: { type: Array, default: () => [] },
  label: { type: String, default: '分类' },
})
const selected = computed(() => splitTags(value.value))
const choices = computed(() =>
  [
    ...new Set([
      ...props.tags,
      ...selected.value,
      '奇幻',
      '升级流',
      'LitRPG',
      '都市',
      '悬疑',
      '言情',
      '科幻',
    ]),
  ].slice(0, 12),
)
function active(tag) {
  return selected.value.some((t) => t.toLowerCase() === tag.toLowerCase())
}
function toggle(tag) {
  value.value = (
    active(tag)
      ? selected.value.filter((t) => t.toLowerCase() !== tag.toLowerCase())
      : [...selected.value, tag]
  ).join('，')
}
</script>
<template>
  <div class="stack tight">
    <label
      >{{ label
      }}<input type="text" v-model="value" placeholder="自定义分类，用逗号分隔" maxlength="400"
    /></label>
    <div class="row wrap tight">
      <button
        class="small genre"
        type="button"
        v-for="tag in choices"
        :key="tag"
        :aria-pressed="active(tag)"
        @click="toggle(tag)"
      >
        {{ tag }}
      </button>
    </div>
  </div>
</template>
