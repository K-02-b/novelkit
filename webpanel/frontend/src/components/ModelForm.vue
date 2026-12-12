<script setup>
import { ref, reactive, computed } from 'vue'
import { KeyRound, Save, Plug, Check, RotateCcw } from '@lucide/vue'
import { post, request, notify, useLoader } from '../api'
import LoadingState from '../components/LoadingState.vue'
const endpoint = '/api/settings/credentials'
const { busy, error, load } = useLoader()
const status = ref(null)
const saving = ref(false)
const verifying = ref(false)
const form = reactive({ API_BASE_URL: '', API_MODEL: '', API_KEY: '' })
const props = defineProps({ embedded: Boolean })
const emit = defineEmits(['saved'])
const feedback = ref('')
function message(text, isError = false) {
  if (props.embedded) feedback.value = text
  else notify(text, isError ? 'error' : 'success')
}
const changed = computed(
  () =>
    !!status.value &&
    (form.API_KEY.trim() ||
      ['API_BASE_URL', 'API_MODEL'].some((k) => form[k] !== status.value.keys[k].value)),
)
function apply(data) {
  status.value = data
  form.API_KEY = ''
  for (const key of ['API_BASE_URL', 'API_MODEL']) form[key] = data.keys[key].value
}
function refresh() {
  load((signal) => request(endpoint, { signal }), apply)
}
refresh()
function allow() {
  return !saving.value && !verifying.value && (!changed.value || confirm('放弃未保存的模型配置吗？'))
}
defineExpose({ allow })
async function save(reset = false) {
  if (saving.value) return
  if (reset && !confirm('将模型地址和模型 ID 恢复为默认值？已保存的密钥会保留。')) return
  saving.value = true
  try {
    const fields = reset ? { API_BASE_URL: '', API_MODEL: '' } : { ...form }
    if (!fields.API_KEY?.trim()) delete fields.API_KEY
    const data = await post(endpoint, fields)
    apply(data.status)
    message(reset ? '已恢复模型默认值' : '模型配置已保存')
    if (!reset && data.status.all_set) emit('saved')
  } catch (e) {
    message(e.message, true)
  } finally {
    saving.value = false
  }
}
async function verify() {
  verifying.value = true
  try {
    const data = await post(endpoint + '/verify')
    message(data.message)
  } catch (e) {
    message(e.message, true)
  } finally {
    verifying.value = false
  }
}
</script>
<template>
  <LoadingState v-if="busy || error" :error="error" @retry="refresh" />
  <form v-else-if="status" :class="['stack', { 'card section': !embedded }]" @submit.prevent="save()">
    <div class="row between wrap">
      <h2 class="row"><KeyRound />模型 API</h2>
      <span class="badge" :class="{ positive: status.all_set }"
        ><Check v-if="status.all_set" />{{ status.all_set ? '已配置密钥' : '尚未设置密钥' }}</span
      >
    </div>
    <p class="muted">
      面板和命令行共用服务器上的
      <code>{{ status.env_path }}</code>。翻译、精修和校对会将相关文本发给下方模型服务。
    </p>
    <p v-if="embedded && feedback" class="alert" role="status">{{ feedback }}</p>
    <fieldset class="stack" :disabled="saving || verifying">
      <label
        >API 地址<input
          type="url"
          autocomplete="off"
          spellcheck="false"
          v-model.trim="form.API_BASE_URL"
          :placeholder="status.keys.API_BASE_URL.default"
      /></label>
      <label
        >模型 ID<input
          autocomplete="off"
          spellcheck="false"
          v-model.trim="form.API_MODEL"
          :placeholder="status.keys.API_MODEL.default"
      /></label>
      <label
        >API Key<input
          type="password"
          autocomplete="new-password"
          spellcheck="false"
          v-model="form.API_KEY"
          :placeholder="status.all_set ? '已配置，留空保留当前密钥' : '请输入模型服务的 API Key'"
      /></label>
      <div class="row wrap">
        <button type="submit" class="primary"><Save />{{ saving ? '保存中…' : '保存模型配置' }}</button>
        <button type="button" @click="verify" :disabled="!status.all_set || !!changed">
          <Plug />{{ verifying ? '验证中…' : '验证连接' }}
        </button>
        <button v-if="!embedded" type="button" class="ghost" @click="save(true)">
          <RotateCcw />恢复默认值
        </button>
      </div>
    </fieldset>
    <p class="quiet">
      {{
        changed
          ? '请先保存更改，再验证连接。'
          : '验证会向已保存的模型地址发送一次简短请求，可能产生少量费用。'
      }}
    </p>
  </form>
</template>
