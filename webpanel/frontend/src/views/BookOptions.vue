<script setup>
import { computed, ref, watch } from 'vue'
import { ChevronDown } from '@lucide/vue'
import { request, workPath, useLoader, usePreference } from '../api'
import { finished } from '../jobs'
import { translationKinds } from '../book'
import { taskGroups, taskLabels, translationTarget } from '../taskModels'
import { useTranslationModels } from '../useTranslationModels'
import TranslationModelPicker from '../components/TranslationModelPicker.vue'
import TranslationSettings from '../components/TranslationSettings.vue'

const props = defineProps({ work: { type: String, required: true } })
const memoryEnabled = usePreference('memory.' + props.work, true, { syncTabs: true })
const { choices, selectModel } = useTranslationModels(props.work)
const picker = ref(null)
const credentials = ref(null)
const { load, error } = useLoader()
const groups = computed(() => (credentials.value ? taskGroups(credentials.value) : []))
const hasDefault = computed(() =>
  groups.value.some((group) => group.id === credentials.value?.active_id),
)
const targets = computed(() =>
  translationKinds.map((kind) => {
    const choice = choices[kind]
    const name = choice?.model || '默认'
    const active = credentials.value?.active_id
    if (!credentials.value || (!choice && !hasDefault.value)) return { kind, name }
    const target = translationTarget(groups.value, active, choice, kind)
    return {
      kind,
      name: target.error ? name : (choice ? '' : '默认 · ') + target.label,
      warning: target.error,
    }
  }),
)
function refreshModels() {
  load(
    (signal) => request('/api/settings/credentials', { signal }),
    (data) => (credentials.value = data),
  )
}
refreshModels()
watch(choices, refreshModels)

const vectors = ref(null)
const { load: loadStatus, error: statusError } = useLoader()
function refreshIndex() {
  loadStatus(
    (signal) => request(workPath(props.work, '/memory/status'), { signal }),
    (data) => (vectors.value = data.semantic),
  )
}
refreshIndex()
watch(finished, (meta) => {
  if (meta.work === props.work && meta.kind === 'index-book') refreshIndex()
})
</script>

<template>
  <div class="narrow book-options">
    <header class="title-row">
      <p class="eyebrow">{{ work }}</p>
      <h1>翻译选项</h1>
    </header>
    <section class="card section stack">
      <div class="stack tight">
        <h2>翻译模型</h2>
        <p class="quiet">当前浏览器按作品记住选择。「默认」跟随全局配置。</p>
      </div>
      <p v-if="error" class="alert" role="alert">
        {{ error }} <button class="small" @click="refreshModels">重试</button>
      </p>
      <small v-else-if="credentials && !hasDefault" class="warn">
        尚未配置默认模型。前往
        <RouterLink class="text-link" to="/settings">模型设置</RouterLink>。
      </small>
      <div class="stack tight">
        <div v-for="{ kind, name, warning } of targets" :key="kind" class="stack tight">
          <button
            class="model-setting"
            :aria-label="taskLabels[kind] + '模型'"
            :aria-describedby="'selected-' + kind"
            aria-haspopup="dialog"
            @click="picker.open(kind)"
          >
            <span>{{ taskLabels[kind] }}</span>
            <strong class="flex" :id="'selected-' + kind">{{ name }}</strong>
            <ChevronDown />
          </button>
          <small v-if="warning" class="warn">{{ warning }}</small>
        </div>
      </div>
      <TranslationModelPicker ref="picker" :choices="choices" @select="selectModel" />
    </section>
    <section class="card section stack">
      <h2>记忆与检索</h2>
      <p v-if="statusError" role="alert" class="alert">
        无法读取索引状态。{{ statusError }}
        <button class="small" @click="refreshIndex">重试</button>
      </p>
      <TranslationSettings
        :work="work"
        :vectors="vectors"
        v-model:memory-enabled="memoryEnabled"
        standalone
      />
    </section>
  </div>
</template>

<style scoped>
.book-options {
  overflow-wrap: anywhere;
}
.model-setting {
  text-align: left;
  min-height: 44px;
  gap: 12px;
}
.model-setting strong {
  white-space: normal;
  text-align: right;
  color: var(--accent);
  font-weight: 500;
}
</style>
