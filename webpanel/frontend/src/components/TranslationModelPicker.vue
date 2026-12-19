<script setup>
import { computed, ref } from 'vue'
import { Check, X } from '@lucide/vue'
import { request, useLoader } from '../api'
import { modelStatus, taskGroups, taskLabels, translationTarget } from '../taskModels'

const props = defineProps({ choices: Object })
const emit = defineEmits(['select'])
const dialog = ref(null)
const { busy, error, load } = useLoader()
const kind = ref('')
const query = ref('')
const groups = ref([])
const active = ref('')
const choice = computed(() => props.choices[kind.value])
const target = computed(() => translationTarget(groups.value, active.value, choice.value, kind.value))
const current = computed(() => groups.value.find((g) => g.id === active.value))
const searchable = computed(() => groups.value.reduce((n, g) => n + g.models.length, 0) > 8)
const results = computed(() => {
  const q = query.value.trim().toLowerCase()
  return groups.value
    .map((group) => ({
      ...group,
      models: group.models
        .filter((id) => (group.name + ' ' + id).toLowerCase().includes(q))
        .map((model) => ({
          model,
          selected: group.id === choice.value?.profile_id && model === choice.value?.model,
          error: modelStatus(group, { model }, kind.value).error,
        })),
    }))
    .filter((group) => group.models.length)
})
function refresh() {
  load(
    (signal) => request('/api/settings/credentials', { signal }),
    (status) => {
      groups.value = taskGroups(status)
      active.value = status.active_id
    },
  )
}
function open(operation) {
  kind.value = operation
  query.value = ''
  refresh()
  dialog.value.showModal()
}
function select(value) {
  emit('select', kind.value, value)
  dialog.value.close()
}
defineExpose({ open })
</script>

<template>
  <dialog ref="dialog" aria-labelledby="translation-model-title">
    <div class="section stack">
      <div class="row between">
        <h2 id="translation-model-title">{{ taskLabels[kind] }}模型</h2>
        <button class="icon ghost" aria-label="关闭模型选择" @click="dialog.close()"><X /></button>
      </div>
      <p v-if="busy" role="status">正在读取配置组…</p>
      <p v-else-if="error" class="alert">{{ error }} <button @click="refresh">重试</button></p>
      <template v-else>
        <p v-if="target.error && (choice || current)" class="warn" role="alert">
          {{ choice?.model || '默认模型' }} · {{ target.error }}
        </p>
        <button class="model-option" aria-label="默认" :aria-pressed="!choice" @click="select(null)">
          <span class="flex">
            <strong>默认</strong>
            <small v-if="current">跟随全局 · {{ current.name }} · {{ current.models[0] }}</small>
            <small v-else>跟随全局，首次使用时需配置模型</small>
          </span>
          <Check v-if="!choice" />
        </button>
        <input
          v-if="searchable"
          type="search"
          v-model="query"
          aria-label="搜索翻译模型"
          placeholder="搜索配置组或模型"
        />
        <div class="stack model-list" v-if="groups.length">
          <div v-for="group of results" :key="group.id" class="stack tight">
            <div>
              <strong>{{ group.name }}</strong>
              <small>{{ group.recipient }}</small>
            </div>
            <button
              v-for="option of group.models"
              :key="option.model"
              class="model-option"
              :data-profile="group.id"
              :data-model="option.model"
              :aria-pressed="option.selected"
              :disabled="!!option.error"
              @click="select({ profile_id: group.id, model: option.model })"
            >
              <span class="flex"
                >{{ option.model }}<small v-if="option.error">{{ option.error }}</small></span
              >
              <Check v-if="option.selected" />
            </button>
          </div>
          <p v-if="!results.length" class="quiet">没有匹配的模型</p>
        </div>
        <p class="quiet">
          当前浏览器会记住本书的{{ taskLabels[kind] }}模型，不会切换全局配置。<RouterLink
            class="text-link"
            to="/settings"
            >管理配置组</RouterLink
          >
        </p>
      </template>
    </div>
  </dialog>
</template>

<style scoped>
.model-list {
  max-height: 42dvh;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.model-option {
  text-align: left;
  white-space: normal;
  min-height: 44px;
}
.model-option[aria-pressed='true'] {
  border-color: var(--accent);
  color: var(--accent);
}
small {
  display: block;
}
.section {
  overflow-wrap: anywhere;
}
</style>
