<script setup>
import { computed } from 'vue'
import ModelCombobox from './ModelCombobox.vue'
import { defaultChoice, initialChoice, modelStatus, taskLabels } from '../taskModels'
import { protocolInfo } from '../profiles'

const props = defineProps({
  groups: Array,
  kind: String,
  imageCount: Number,
  disabled: Boolean,
  following: Boolean,
  refreshingId: String,
})
const emit = defineEmits(['refresh', 'default'])
const choice = defineModel({ type: Object, required: true })
const image = computed(() => props.kind === 'image')
const label = computed(() => taskLabels[props.kind])
const group = computed(() => props.groups.find((g) => g.id === choice.value.profile_id))
const subscription = computed(() => protocolInfo(group.value?.protocol).subscription)
const status = computed(() => modelStatus(group.value, choice.value, props.kind, props.imageCount))
const active = computed(() => props.groups.find((g) => g.active))
const defaultLabel = computed(() =>
  active.value ? active.value.name + ' · ' + active.value.models[0] : '请先设置全局模型',
)
function follow() {
  emit('default', defaultChoice(props.groups, props.kind))
}
function pick(id) {
  if (!id) return follow()
  const target = props.groups.find((g) => g.id === id)
  const selected = initialChoice([target], id, {}, props.kind)
  if (image.value && !protocolInfo(target.protocol).subscription) selected.mode = choice.value.mode
  choice.value = selected
}
</script>

<template>
  <div class="stack tight">
    <div v-if="groups.length" class="choices">
      <label>
        {{ label }}配置组
        <select
          :aria-label="label + '配置组'"
          :value="following ? '' : choice.profile_id"
          :disabled="disabled"
          @change="pick($event.target.value)"
        >
          <option value="">默认</option>
          <option v-if="!group && !following && choice.profile_id" :value="choice.profile_id" disabled>
            配置组已移除
          </option>
          <option v-for="entry of groups" :key="entry.id" :value="entry.id">{{ entry.name }}</option>
        </select>
      </label>
      <div class="stack tight">
        <span>{{ label }}模型</span>
        <ModelCombobox
          :key="choice.profile_id"
          :aria-label="label + '模型'"
          :options="group?.models || []"
          :default-label="defaultLabel"
          :following="following"
          @default="follow"
          :capabilities="group?.capabilities"
          :model-value="choice.model"
          :allow-custom="false"
          :disabled="disabled || !group"
          :refreshable="!!group"
          :refreshing="refreshingId === group?.id"
          placeholder="搜索已保存的模型"
          @refresh="emit('refresh', group.id)"
          @update:model-value="choice = { ...choice, model: $event }"
        />
      </div>
    </div>
    <small v-if="following && active" class="current-default">跟随默认 · {{ defaultLabel }}</small>
    <p v-if="status.error" class="warn">
      {{ status.error }}
      <RouterLink v-if="!group?.models.length" class="text-link" to="/settings">模型设置</RouterLink>
    </p>
    <small v-else>
      {{ group.recipient }}
      <span v-if="subscription && image">
        ·
        {{
          group.protocol === 'codex'
            ? '主模型调用内置生图工具，最多 6 张参考图和 1 张修改底图。'
            : '实际生图模型由服务选择。参考图含底图最多 ' + subscription.maxReferences + ' 张。'
        }}</span
      >
      <span v-else-if="status.unknown">
        · 服务未确认{{ image ? '生图' : '文本输出' }}能力，可以尝试调用。</span
      >
    </small>
    <details v-if="image && group && !subscription" class="cover-advanced">
      <summary>高级设置</summary>
      <label class="row tight"
        >生图方式
        <select
          class="flex"
          aria-label="生图方式"
          :value="choice.mode"
          @change="choice = { ...choice, mode: $event.target.value }"
          :disabled="disabled"
        >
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
.current-default {
  overflow-wrap: anywhere;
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
