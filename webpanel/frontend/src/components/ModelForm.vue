<script setup>
import { ref, reactive, computed, onBeforeUnmount } from 'vue'
import { KeyRound, Save, Plug, Check } from '@lucide/vue'
import { post, request, notify, useLoader } from '../api'
import { modelList, mergeDiscovered } from '../profiles'
import LoadingState from './LoadingState.vue'

const props = defineProps({ embedded: Boolean })
const emit = defineEmits(['saved'])
const endpoint = '/api/settings/credentials'
const { busy, error, load } = useLoader()
const status = ref(null)
const selected = ref('')
const form = reactive({ name: '', base_url: '', model: '', models: '', api_key: '' })
const pending = ref('')
const feedback = ref('')
const conflict = ref(false)
const details = ref(null)
const profile = computed(() => status.value?.profiles.find((group) => group.id === selected.value))
const active = computed(() => selected.value === status.value?.active_id)
const configured = computed(() => !!profile.value?.configured)
const defaultModel = computed(() => status.value?.keys.API_MODEL.default || '')
const defaultUrl = computed(() => status.value?.keys.API_BASE_URL.default || '')
const newAddress = computed(
  () =>
    configured.value &&
    (form.base_url || defaultUrl.value).replace(/\/+$/, '') !==
      (profile.value.base_url || defaultUrl.value).replace(/\/+$/, ''),
)
const models = computed(() => modelList(form.models, form.model))
const choices = computed(() => models.value.filter((id) => form.model || id !== defaultModel.value))
const changed = computed(() => {
  const saved = profile.value
  return (
    !!form.api_key.trim() ||
    form.name !== (saved?.name ?? '') ||
    form.base_url !== (saved?.base_url ?? '') ||
    form.model !== (saved?.model ?? '') ||
    form.models !== (saved?.models ?? []).join('\n')
  )
})
const submitLabel = computed(() => {
  if (active.value) return configured.value ? '保存更改' : '保存模型配置'
  return changed.value || !configured.value ? '保存并启用' : '启用此配置组'
})
function edit(id) {
  selected.value = id
  const saved = profile.value
  form.name = saved?.name ?? ''
  form.base_url = saved?.base_url ?? ''
  form.model = saved?.model ?? ''
  form.models = (saved?.models ?? []).join('\n')
  form.api_key = ''
  feedback.value = ''
}
function apply(data) {
  status.value = data
  conflict.value = false
  edit(data.active_id)
}
function refresh() {
  if (status.value && !allow()) return
  load((signal) => request(endpoint, { signal }), apply)
}
refresh()
function allow() {
  return !pending.value && (!changed.value || confirm('放弃未保存的模型配置吗？'))
}
defineExpose({ allow })
onBeforeUnmount(() => {
  form.api_key = ''
})
function choose(event) {
  if (allow()) edit(event.target.value)
  else event.target.value = selected.value
}
function message(text) {
  if (props.embedded) feedback.value = text
  else notify(text)
}
function fail(e) {
  feedback.value = e.message
  conflict.value = e.status === 409
}
async function write(change) {
  if (pending.value) return
  pending.value = change.action
  feedback.value = ''
  try {
    const { status: updated } = await post(endpoint, {
      ...change,
      version: status.value.version,
      id: selected.value,
    })
    apply(updated)
    if (change.action === 'delete_profile') message('已删除配置组')
    else {
      message('已启用「' + profile.value.name + '」')
      if (updated.all_set) emit('saved')
    }
  } catch (e) {
    fail(e)
  } finally {
    pending.value = ''
  }
}
function save() {
  if (active.value && !changed.value && configured.value) return
  if (!changed.value && configured.value) return write({ action: 'activate_profile' })
  if ((!configured.value || newAddress.value) && !form.api_key.trim()) {
    details.value.open = true
    feedback.value = '请填写这个服务的 API Key。'
    return
  }
  if (models.value.length > 500 || models.value.some((id) => id.length > 256)) {
    details.value.open = true
    feedback.value = '每组最多 500 个模型，每个 ID 最长 256 字。'
    return
  }
  write({
    action: 'save_profile',
    name: form.name,
    base_url: form.base_url,
    model: form.model,
    models: models.value,
    api_key: form.api_key.trim(),
    activate: true,
  })
}
function drop() {
  if (!confirm('删除配置组「' + profile.value.name + '」及其密钥和模型列表？')) return
  write({ action: 'delete_profile' })
}
async function verify() {
  if (pending.value || changed.value || !active.value || !configured.value) return
  pending.value = 'verify'
  feedback.value = ''
  try {
    const data = await post(endpoint + '/verify', { version: status.value.version })
    const { added, list } = mergeDiscovered(
      form.models,
      form.model || defaultModel.value,
      data.models || [],
    )
    if (added) {
      form.models = list
      feedback.value = '发现 ' + added + ' 个新模型，可在列表中取舍。保存更改后才会写入配置组。'
    }
    message(data.message)
  } catch (e) {
    fail(e)
  } finally {
    pending.value = ''
  }
}
</script>

<template>
  <LoadingState v-if="busy || error" :error="error" @retry="refresh" />
  <form
    v-else-if="status"
    :class="['model-config stack', { 'card section': !embedded }]"
    @submit.prevent="save"
    autocomplete="off"
  >
    <div v-if="!embedded" class="row between wrap">
      <h2 class="row"><KeyRound />模型 API</h2>
      <span class="badge" :class="{ positive: configured && !newAddress }">
        <Check v-if="configured && !newAddress" />{{
          configured && !newAddress ? '已配置密钥' : '待填写密钥'
        }}
      </span>
    </div>
    <fieldset class="stack" :disabled="!!pending">
      <div class="group-pickers">
        <label
          >配置组
          <select aria-label="配置组" :value="selected" @change="choose">
            <option v-for="item in status.profiles" :key="item.id" :value="item.id">
              {{ item.name }}{{ item.id === status.active_id ? ' · 当前' : '' }}
            </option>
            <option value="" :disabled="status.profiles.length >= 50">＋ 新建配置组</option>
          </select>
        </label>
        <label v-if="configured"
          >当前模型
          <select aria-label="当前模型" v-model="form.model">
            <option v-if="!form.model" value="">{{ defaultModel }}</option>
            <option v-for="id in choices" :key="id" :value="id">
              {{ id }}
            </option>
          </select>
        </label>
      </div>
      <p v-if="configured" class="quiet">
        {{ active && !newAddress ? '服务地址' : '启用后将使用' }} · {{ form.base_url || defaultUrl }}
      </p>
      <details :key="selected + '-' + configured" ref="details" :open="!configured">
        <summary>连接与模型列表</summary>
        <div class="stack">
          <label
            >配置组名称
            <input
              autocomplete="off"
              v-model.trim="form.name"
              required
              maxlength="48"
              placeholder="例如 日常翻译"
            />
          </label>
          <label
            >API 地址
            <input
              type="url"
              autocomplete="off"
              spellcheck="false"
              maxlength="2048"
              v-model.trim="form.base_url"
              :placeholder="defaultUrl"
            />
          </label>
          <label
            >API Key
            <input
              type="password"
              autocomplete="new-password"
              spellcheck="false"
              maxlength="4096"
              :required="!configured || newAddress"
              v-model="form.api_key"
              :placeholder="configured && !newAddress ? '留空保留此组密钥' : '请输入该服务的 API Key'"
            />
          </label>
          <p v-if="newAddress" class="warn">服务地址已更改，请重新填写对应的密钥。</p>
          <label
            >模型 ID
            <input
              autocomplete="off"
              spellcheck="false"
              v-model.trim="form.model"
              maxlength="256"
              :placeholder="defaultModel"
            />
          </label>
          <label
            >更多可选模型
            <textarea
              v-model="form.models"
              rows="3"
              spellcheck="false"
              autocomplete="off"
              placeholder="每行一个模型 ID，也可保存后验证连接，读取服务提供的模型"
            />
          </label>
          <p class="quiet">
            当前模型会自动保留。地址和模型 ID 留空时分别使用 {{ defaultUrl }} 和 {{ defaultModel }}。
          </p>
          <div v-if="profile && !active">
            <button type="button" class="ghost danger small" @click="drop">删除此配置组</button>
          </div>
        </div>
      </details>
      <p v-if="feedback" class="alert" role="status">
        {{ feedback }}
        <button v-if="conflict" type="button" class="small" @click="refresh">重新加载</button>
      </p>
      <div class="row wrap">
        <button v-if="!active || changed || !configured" type="submit" class="primary">
          <Save />{{ pending && pending !== 'verify' ? '处理中…' : submitLabel }}
        </button>
        <template v-if="active && configured && !changed">
          <button type="button" @click="verify">
            <Plug />{{ pending === 'verify' ? '验证中…' : '验证连接' }}
          </button>
          <span class="quiet">向当前服务请求模型列表</span>
        </template>
      </div>
    </fieldset>
    <p class="quiet">面板和命令行共用已启用的配置组。翻译与审校会向该服务发送相关正文。</p>
  </form>
</template>

<style scoped>
.model-config {
  overflow-wrap: anywhere;
}
.group-pickers {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
}
.group-pickers label {
  flex: 1 1 200px;
  min-width: 0;
}
.model-config details {
  border-block: 1px solid var(--line);
  padding-block: 14px;
  min-width: 0;
}
.model-config details p {
  margin: 0;
}
.model-config summary {
  font-size: 14px;
}
.model-config details[open] > summary {
  margin-bottom: 18px;
}
</style>
