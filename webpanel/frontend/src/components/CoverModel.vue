<script setup>
import { computed } from 'vue'
import ModelCombobox from './ModelCombobox.vue'
import { initialChoice, modelStatus } from '../cover'

const props = defineProps({ groups: Array, kind: String, hasImages: Boolean, disabled: Boolean })
const choice = defineModel({ type: Object, required: true })
const image = computed(() => props.kind === 'image')
const label = computed(() => (image.value ? '生图' : '总结'))
const group = computed(() => props.groups.find((g) => g.id === choice.value.profile_id))
const status = computed(() => modelStatus(group.value, choice.value, props.kind, props.hasImages))
function pick(id) {
  const selected = initialChoice(
    props.groups.filter((g) => g.id === id),
    id,
    {},
    props.kind,
  )
  choice.value = { ...choice.value, profile_id: id, model: selected.model }
}
</script>

<template>
  <div class="stack tight">
    <div v-if="groups.length" class="choices">
      <label>
        {{ label }}配置组
        <select
          :aria-label="label + '配置组'"
          :value="choice.profile_id"
          :disabled="disabled"
          @change="pick($event.target.value)"
        >
          <option v-if="!group" value="" disabled>请选择配置组</option>
          <option v-for="entry of groups" :key="entry.id" :value="entry.id">{{ entry.name }}</option>
        </select>
      </label>
      <div class="stack tight">
        <span>{{ label }}模型</span>
        <ModelCombobox
          :key="choice.profile_id"
          :aria-label="label + '模型'"
          :options="group?.models || []"
          :capabilities="group?.capabilities"
          :model-value="choice.model"
          :allow-custom="false"
          :disabled="disabled || !group?.models.length"
          placeholder="搜索已保存的模型"
          @update:model-value="choice = { ...choice, model: $event }"
        />
      </div>
    </div>
    <p v-if="status.error" class="warn">
      {{ status.error }}
      <RouterLink v-if="!group?.models.length" class="text-link" to="/settings">模型设置</RouterLink>
    </p>
    <small v-else>
      {{ group.recipient }}
      <span v-if="status.unknown">
        · 服务未确认{{ image ? '生图' : '文本输出' }}能力，可以尝试调用。</span
      >
    </small>
    <details v-if="image && group" class="cover-advanced">
      <summary>高级设置</summary>
      <label class="row tight"
        >生图方式
        <select class="flex" aria-label="生图方式" v-model="choice.mode" :disabled="disabled">
          <option value="auto">自动选择</option>
          <option value="images">Images 图片接口</option>
          <option value="chat">Chat 多模态输出</option>
          <option value="responses">Responses 生图工具</option>
        </select>
      </label>
      <small>不同服务支持的方式各不相同。使用 Responses 时请选择能调用生图工具的模型。</small>
    </details>
  </div>
</template>

<style scoped>
.choices {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
  gap: 12px;
}
.choices > * {
  min-width: 0;
}
.cover-advanced summary,
.warn {
  font-size: 13px;
}
.cover-advanced summary {
  color: var(--muted);
}
.cover-advanced summary:hover {
  color: var(--text);
}
.cover-advanced[open] > * {
  margin-bottom: 8px;
}
@media (max-width: 540px) {
  .choices {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
