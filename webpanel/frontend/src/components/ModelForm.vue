<script setup>
import { ref, shallowRef, reactive, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { KeyRound, Save, Plug, Check, RefreshCw } from '@lucide/vue'
import { post, request, notify, useLoader } from '../api'
import {
  PROTOCOLS,
  protocolInfo,
  protocolChange,
  connectionFields,
  inspectEndpoint,
  modelList,
  mergeDiscovered,
  refreshNotice,
  capabilityRecords,
  capabilitiesChanged,
  capabilitySummary,
} from '../profiles'
import LoadingState from './LoadingState.vue'
import ModelCombobox from './ModelCombobox.vue'

const props = defineProps({ embedded: Boolean })
const emit = defineEmits(['saved'])
const endpoint = '/api/settings/credentials'
const { busy, error, load } = useLoader()
const status = ref(null)
const selected = ref('')
const form = reactive({
  name: '',
  protocol: 'openai_chat',
  base_url: '',
  model: '',
  models: '',
  api_key: '',
})
const pending = ref('')
const discovering = ref(false)
const discoverNote = ref('')
const prune = ref(false)
const feedback = ref('')
const conflict = ref(false)
const syncError = ref(false)
const details = ref(null)
let autoFetchTimer = null
let probe = null
const discovery = shallowRef(null)

const profile = computed(() => status.value?.profiles.find((group) => group.id === selected.value))
const shared = computed(() =>
  status.value?.profiles.find((group) => group.id === status.value.active_id),
)
const active = computed(() => selected.value === status.value?.active_id)
// First-time setup needs a working default. After that, saving another group
// never changes the shared service. Only the dedicated button can switch it.
const saveAsDefault = computed(() => active.value || !status.value.profiles.some((p) => p.configured))
const configured = computed(() => !!profile.value?.configured)
const activeProtocol = computed(() => protocolInfo(form.protocol))
const subscription = computed(() => activeProtocol.value.subscription)
const defaultModel = computed(
  () => subscription.value?.defaultModel || status.value?.keys.API_MODEL.default || '',
)
const defaultUrl = computed(() => status.value?.keys.API_BASE_URL.default || '')
const endpointPreview = computed(() => inspectEndpoint(form.base_url, form.protocol, defaultUrl.value))
const newAddress = computed(
  () =>
    configured.value &&
    endpointPreview.value.normalized !==
      inspectEndpoint(profile.value.base_url, profile.value.protocol, defaultUrl.value).normalized,
)
const canDiscover = computed(
  () =>
    !!subscription.value ||
    (endpointPreview.value.valid &&
      (Boolean(form.api_key.trim()) || (configured.value && !newAddress.value))),
)
const selectedModel = computed(() => form.model || subscription.value?.defaultModel || '')
const models = computed(() => modelList(form.models, selectedModel.value))
const metadata = computed(() => {
  if (discovery.value) return discovery.value
  if (
    form.protocol !== profile.value?.protocol ||
    form.base_url !== profile.value?.base_url ||
    form.api_key.trim()
  ) {
    return null
  }
  return profile.value
})
const capabilities = computed(() => capabilityRecords(metadata.value?.capabilities, models.value))
const capabilitiesDirty = computed(() =>
  capabilitiesChanged(profile.value?.capabilities, capabilities.value, models.value),
)
const choices = computed(() => models.value.filter((id) => form.model || id !== defaultModel.value))
const comboboxOptions = computed(() => {
  if (!form.model && defaultModel.value && !choices.value.includes(defaultModel.value)) {
    return [defaultModel.value, ...choices.value]
  }
  return choices.value
})
const changed = computed(() => {
  const saved = profile.value
  return (
    !!form.api_key.trim() ||
    form.name !== (saved?.name ?? '') ||
    form.protocol !== (saved?.protocol ?? 'openai_chat') ||
    form.base_url !== (saved?.base_url ?? '') ||
    form.model !== (saved?.model ?? '') ||
    form.models !== (saved?.models ?? []).join('\n') ||
    capabilitiesDirty.value
  )
})
const savedCatalog = computed(() => configured.value && !changed.value && !conflict.value)
const refreshing = computed(() => pending.value === 'refresh')
watch(savedCatalog, (ready) => {
  if (!ready) prune.value = false
})
const submitLabel = computed(() => {
  if (active.value) return configured.value ? '保存更改' : '保存模型配置'
  return saveAsDefault.value ? '保存并启用' : '仅保存配置组'
})
function cancelAutoFetch() {
  clearTimeout(autoFetchTimer)
  autoFetchTimer = null
}
function cancelProbe() {
  cancelAutoFetch()
  probe?.abort()
  probe = null
  if (pending.value === 'verify') pending.value = ''
  discovering.value = false
  discoverNote.value = ''
}
function resetDiscovery() {
  cancelProbe()
  discovery.value = null
  if (!conflict.value) feedback.value = ''
}
function edit(id) {
  resetDiscovery()
  prune.value = false
  selected.value = id
  const saved = profile.value
  form.name = saved?.name ?? ''
  form.protocol = saved?.protocol ?? 'openai_chat'
  form.base_url = saved?.base_url ?? ''
  form.model = saved?.model ?? ''
  form.models = (saved?.models ?? []).join('\n')
  form.api_key = ''
  feedback.value = ''
  conflict.value = false
}
function apply(data, id = data.active_id) {
  status.value = data
  syncError.value = false
  edit(id)
}
function refresh() {
  if (status.value && !allow()) return
  cancelProbe()
  checking?.abort()
  load((signal) => request(endpoint, { signal }), apply)
}
// Check only while the form is visible. A slow read must never replace a
// pending save, a newer response, or edits made while the request was in flight.
let checking, timer
async function sync() {
  const current = status.value
  if (!current || busy.value || error.value || pending.value || document.hidden || checking) return
  if (conflict.value && changed.value) return
  checking = new AbortController()
  const { signal } = checking
  const timeout = setTimeout(() => checking?.abort(), 10000)
  try {
    const data = await request(endpoint + '?version=' + current.version, { signal })
    if (signal.aborted || status.value !== current || pending.value || busy.value) return
    syncError.value = false
    if (data.unchanged || data.version === current.version) return
    if (changed.value) {
      cancelProbe()
      feedback.value = '其他设备已更新配置组。这里的修改尚未保存，重新加载会放弃这些修改。'
      conflict.value = true
      return
    }
    const keep = !active.value && (!selected.value || data.profiles.some((p) => p.id === selected.value))
    apply(data, keep ? selected.value : data.active_id)
    if (props.embedded && data.all_set) emit('saved')
    else message('已同步服务器上的配置组')
  } catch {
    if (status.value === current && !busy.value && !pending.value) syncError.value = true
  } finally {
    clearTimeout(timeout)
    checking = null
  }
}
onMounted(() => {
  window.addEventListener('focus', sync)
  window.addEventListener('online', sync)
  document.addEventListener('visibilitychange', sync)
  timer = setInterval(sync, 15000)
})
refresh()
function allow() {
  return !pending.value && (!changed.value || confirm('放弃未保存的模型配置吗？'))
}
defineExpose({ allow })
onBeforeUnmount(() => {
  cancelProbe()
  clearInterval(timer)
  window.removeEventListener('focus', sync)
  window.removeEventListener('online', sync)
  document.removeEventListener('visibilitychange', sync)
  checking?.abort()
  form.api_key = ''
})
function choose(event) {
  if (allow()) edit(event.target.value)
  else event.target.value = selected.value
}
function switchProtocol(protocol) {
  Object.assign(form, protocolChange(form.protocol, protocol))
}
function message(text) {
  if (props.embedded) feedback.value = text
  else notify(text)
}
function fail(e) {
  feedback.value = e.message
  // A running job also returns 409. Only require a reload if the version changed.
  if (e.status === 409) queueMicrotask(sync)
}
function applySuggestion() {
  const { suggestion, suggestedProtocol } = endpointPreview.value
  if (suggestion) form.base_url = suggestion
  if (suggestedProtocol) form.protocol = suggestedProtocol
}
// A saved group is refreshed in place. No credentials, connection overrides
// or pending drafts are sent. In particular a standby group stays on screen.
async function refreshSaved() {
  if (pending.value || !savedCatalog.value) return
  const id = selected.value
  const remove = prune.value && details.value?.open
  if (
    remove &&
    !confirm(
      '从「' +
        profile.value.name +
        '」移除服务商曾列出、本次未返回的模型？当前模型会保留。使用已移除模型的作品需要重新选模型。',
    )
  )
    return
  cancelProbe()
  feedback.value = ''
  pending.value = 'refresh'
  try {
    const data = await post(endpoint + '/refresh', {
      id,
      version: status.value.version,
      ...(remove && { prune: true }),
    })
    apply(data.status, id)
    discoverNote.value = refreshNotice(data)
  } catch (e) {
    fail(e)
  } finally {
    pending.value = ''
  }
}

// Discovery for an unsaved connection and connection checks only preview
// results. Cancelled requests must never write into another group's draft.
async function fetchModels(mode = 'manual') {
  if (pending.value || conflict.value || !canDiscover.value) return
  const verify = mode === 'verify'
  if (verify && (changed.value || !active.value || !configured.value)) return
  cancelProbe()
  feedback.value = ''
  const controller = new AbortController()
  probe = controller
  const current = form.model
  const manual = form.models
  const body = { version: status.value.version }
  if (verify) {
    pending.value = 'verify'
  } else {
    discovering.value = true
    discoverNote.value = mode === 'auto' ? '正在自动获取可用模型列表…' : '正在刷新模型列表…'
    Object.assign(body, { id: selected.value, ...connectionFields(form) })
  }
  try {
    const data = await request(endpoint + (verify ? '/verify' : '/models'), {
      method: 'POST',
      body,
      signal: controller.signal,
    })
    if (controller.signal.aborted) return
    if (form.model !== current || form.models !== manual) {
      discoverNote.value = '模型选择或列表有变动，请重新刷新。'
      return
    }
    const ids = data.models || []
    if (!ids.length) {
      discoverNote.value = '服务未返回有效模型，已保留原列表和模型能力。'
      return
    }
    // Prefer an account model over the starter ID when a new subscription
    // does not actually list that ID. Never replace a saved or manual choice.
    const useCatalog =
      subscription.value &&
      !verify &&
      profile.value?.protocol !== form.protocol &&
      current === subscription.value.defaultModel &&
      !manual &&
      ids.length &&
      !ids.includes(current)
    const { added, list } = mergeDiscovered(manual, useCatalog ? '' : current, ids)
    if (added) form.models = list
    if (useCatalog || (!verify && !current && ids.length)) form.model = ids[0]
    discovery.value = {
      capabilities: data.capabilities,
      capabilities_source: data.capabilities_source,
    }
    if (verify) {
      message(data.message)
      if (added || capabilitiesDirty.value) {
        const note = added ? '发现 ' + added + ' 个新模型。' : '模型能力信息已更新。'
        feedback.value = note + '保存更改后才会写入配置组。'
      }
    } else {
      discoverNote.value =
        `已获取 ${ids.length} 个模型（新增 ${added} 个）。` +
        (added || capabilitiesDirty.value ? '保存后生效。' : '')
    }
  } catch (e) {
    if (controller.signal.aborted) return
    if (verify || e.status === 409) {
      discoverNote.value = ''
      fail(e)
    } else discoverNote.value = e.message || '获取模型列表失败，请手动输入模型 ID。'
  } finally {
    if (probe === controller) {
      probe = null
      discovering.value = false
      if (verify) pending.value = ''
    }
  }
}
const connection = [() => form.base_url, () => form.api_key, () => form.protocol]
watch(connection, resetDiscovery, { flush: 'sync' })
watch(connection, () => {
  if (subscription.value || pending.value || form.model.trim() || form.models.trim()) return
  if (!form.base_url.trim() || !endpointPreview.value.valid) return
  if (form.api_key.trim().length < 6 && (!configured.value || newAddress.value)) return
  autoFetchTimer = setTimeout(() => {
    if (!form.model.trim() && !form.models.trim()) fetchModels('auto')
  }, 750)
})
async function write(change) {
  if (pending.value || conflict.value) return
  cancelProbe()
  pending.value = change.action
  feedback.value = ''
  try {
    const { status: updated } = await post(endpoint, {
      ...change,
      version: status.value.version,
      id: selected.value,
    })
    if (change.activate === false) {
      // A new group gets its ID on the server. Group names are unique.
      const id = selected.value || updated.profiles.find((p) => p.name === change.name)?.id
      apply(updated, id)
      message('已保存「' + profile.value.name + '」，全局默认仍为「' + shared.value.name + '」')
      return
    }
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
  cancelAutoFetch()
  if (!changed.value && configured.value) return
  if (!endpointPreview.value.valid && form.base_url.trim()) {
    details.value.open = true
    feedback.value = endpointPreview.value.warning
    return
  }
  if (!subscription.value && (!configured.value || newAddress.value) && !form.api_key.trim()) {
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
    ...connectionFields(form),
    model: selectedModel.value,
    models: models.value,
    capabilities: capabilities.value,
    capabilities_source: metadata.value?.capabilities_source || '',
    activate: saveAsDefault.value,
  })
}
function activate() {
  if (active.value || !savedCatalog.value || pending.value) return
  const prompt = `将所有设备和命令行的默认配置组从「${shared.value.name}」切换为「${profile.value.name}」？`
  if (confirm(prompt)) write({ action: 'activate_profile' })
}
function drop() {
  const removal = subscription.value ? '及其模型列表？不会退出订阅账号。' : '及其密钥和模型列表？'
  if (!confirm('删除配置组「' + profile.value.name + '」' + removal)) return
  write({ action: 'delete_profile' })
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
      <h2 class="row"><KeyRound />模型服务</h2>
      <span v-if="subscription" class="badge">{{
        profile?.protocol === form.protocol ? '已保存订阅组' : '使用订阅'
      }}</span>
      <span v-else class="badge" :class="{ positive: configured && !newAddress }">
        <Check v-if="configured && !newAddress" />{{
          configured && !newAddress ? '已配置密钥' : '待填写密钥'
        }}
      </span>
    </div>
    <fieldset class="stack" :disabled="!!pending">
      <div class="group-pickers">
        <label
          >配置组
          <select aria-label="配置组" :value="selected" :disabled="conflict" @change="choose">
            <option v-for="item in status.profiles" :key="item.id" :value="item.id">
              {{ item.name }}{{ item.id === status.active_id ? ' · 当前' : '' }}
            </option>
            <option value="" :disabled="status.profiles.length >= 50">＋ 新建配置组</option>
          </select>
        </label>
        <div v-if="configured || models.length" class="catalog-picker stack tight">
          <div class="row between wrap tight">
            <span>当前模型</span>
            <button
              v-if="savedCatalog"
              type="button"
              class="inline catalog-refresh"
              aria-label="重新拉取模型列表"
              :aria-busy="refreshing"
              :disabled="!!pending"
              title="从此配置组重新获取模型及能力并自动保存"
              @click="refreshSaved"
            >
              <RefreshCw :size="15" :class="{ spin: refreshing }" />
              {{ refreshing ? '正在拉取…' : '重新拉取模型列表' }}
            </button>
          </div>
          <ModelCombobox
            aria-label="当前模型"
            v-model="form.model"
            :key="selected"
            :options="comboboxOptions"
            :capabilities="capabilities"
            :placeholder="defaultModel || '输入关键字搜索或填写模型 ID'"
            :disabled="!!pending"
          />
        </div>
      </div>
      <p v-if="configured || models.length" class="model-capabilities quiet">
        {{ capabilitySummary(capabilities[form.model || defaultModel]) }}
      </p>
      <p v-if="configured && discoverNote" class="quiet catalog-note" role="status">
        {{ discoverNote }}
      </p>
      <p v-if="subscription" class="quiet">
        {{ activeProtocol.label }} 使用面板所在机器的登录状态。请用运行面板的同一用户执行
        <code>{{ subscription.login }}</code>。
      </p>
      <p v-else-if="configured && !protocolInfo(profile.protocol).subscription" class="quiet">
        {{ active && !newAddress ? '服务地址' : '启用后将使用' }} · {{ activeProtocol.label }} ·
        {{ endpointPreview.normalized || form.base_url || defaultUrl }}
      </p>
      <details
        :key="selected + '-' + configured"
        ref="details"
        :open="!configured"
        @toggle="!$event.target.open && (prune = false)"
      >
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
            >接口协议 / 请求方式
            <select
              aria-label="接口协议"
              :value="form.protocol"
              @change="switchProtocol($event.target.value)"
            >
              <option v-for="p in PROTOCOLS" :key="p.id" :value="p.id">
                {{ p.label }}
              </option>
            </select>
          </label>
          <p
            v-if="subscription && configured && !protocolInfo(profile.protocol).subscription"
            class="warn"
          >
            保存后将移除此组原有的服务地址和密钥。如需保留，请新建配置组。
          </p>
          <p v-if="activeProtocol.hint" class="quiet">{{ activeProtocol.hint }}</p>
          <label v-if="!subscription"
            >API 地址
            <input
              type="text"
              autocomplete="off"
              spellcheck="false"
              maxlength="2048"
              v-model.trim="form.base_url"
              :placeholder="activeProtocol.placeholder || defaultUrl"
            />
          </label>
          <div v-if="endpointPreview.chatUrl" class="endpoint-preview quiet">
            <div>
              实际对话接口：<code>POST {{ endpointPreview.chatUrl }}</code>
            </div>
            <div>
              模型列表接口：<code>GET {{ endpointPreview.modelsUrl }}</code>
            </div>
          </div>
          <p v-if="endpointPreview.warning" class="warn">
            {{ endpointPreview.warning }}
            <a
              v-if="endpointPreview.suggestion"
              href="#"
              class="text-link"
              @click.prevent="applySuggestion"
              >一键修正为 {{ endpointPreview.suggestion }}</a
            >
          </p>
          <label v-if="!subscription"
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
          <p v-if="newAddress && !subscription" class="warn">服务地址已更改，请重新填写对应的密钥。</p>
          <label
            >模型 ID
            <ModelCombobox
              aria-label="模型 ID"
              v-model="form.model"
              :options="models"
              :capabilities="capabilities"
              :placeholder="defaultModel"
              :disabled="!!pending"
              commit-on-input
            />
          </label>
          <div v-if="savedCatalog" class="stack tight">
            <label class="check">
              <input v-model="prune" type="checkbox" aria-label="移除服务商未返回的旧模型" />
              移除服务商未返回的旧模型
            </label>
            <small
              >默认保留旧模型。勾选后，点上方「重新拉取模型列表」时可清理旧模型。当前模型和仅手填的 ID
              会保留。</small
            >
          </div>
          <div v-else-if="!conflict" class="row wrap tight">
            <button
              type="button"
              class="small"
              :disabled="discovering || !canDiscover"
              @click="fetchModels()"
            >
              <RefreshCw :class="{ spin: discovering }" />{{
                discovering ? '获取模型列表中…' : '刷新模型列表'
              }}
            </button>
            <span v-if="subscription" class="quiet">刷新会检查登录状态，不消耗订阅额度。</span>
            <span v-else class="quiet">填写地址与 Key 后将自动拉取，也可随时手动刷新</span>
          </div>
          <p v-if="!configured && discoverNote" class="quiet" role="status">{{ discoverNote }}</p>
          <label
            >更多可选模型
            <textarea
              v-model="form.models"
              rows="3"
              spellcheck="false"
              autocomplete="off"
              placeholder="每行一个模型 ID，可自动拉取或手动补充"
            />
          </label>
          <p v-if="subscription" class="quiet">可手动填写模型 ID，留空时使用 {{ defaultModel }}。</p>
          <p v-else class="quiet">
            当前模型会自动保留。地址和模型 ID 留空时分别使用 {{ activeProtocol.placeholder }} 和
            {{ defaultModel }}。
          </p>
          <div v-if="profile && !active && !changed && !conflict">
            <button type="button" class="ghost danger small" @click="drop">删除此配置组</button>
          </div>
        </div>
      </details>
      <p v-if="syncError" class="warn" role="status">暂时无法同步配置组，连接恢复后会自动重试。</p>
      <p v-if="feedback" class="alert" role="status">
        {{ feedback }}
        <button v-if="conflict" type="button" class="small" @click="refresh">重新加载</button>
      </p>
      <div v-if="!conflict" class="row wrap">
        <button v-if="changed || !configured" type="submit" class="primary">
          <Save />{{ pending && !refreshing ? '处理中…' : submitLabel }}
        </button>
        <button v-else-if="!active" type="button" @click="activate">
          <Check />{{ pending === 'activate_profile' ? '启用中…' : '启用此配置组' }}
        </button>
        <template v-else>
          <button type="button" @click="fetchModels('verify')">
            <Plug />{{ pending === 'verify' ? '验证中…' : '验证连接' }}
          </button>
          <span class="quiet">{{
            subscription ? '检查订阅登录状态，不消耗订阅额度。' : '向当前服务请求模型列表'
          }}</span>
        </template>
        <span v-if="!saveAsDefault" class="quiet">全局默认 · {{ shared.name }}</span>
      </div>
    </fieldset>
    <p class="quiet">
      配置组保存在服务器上。所有设备和命令行共用全局默认组，指定了配置组的任务沿用各自的选择。翻译与审校会向所选服务发送相关正文。<template
        v-if="subscription"
        >调用模型会消耗订阅额度。</template
      >
    </p>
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
  align-items: flex-end;
}
.group-pickers > * {
  flex: 1 1 220px;
  min-width: 0;
}
.catalog-picker {
  font-weight: 500;
}
button.catalog-refresh {
  font-size: 13px;
  min-height: 32px;
  margin-block: -5px;
}
.catalog-note,
.model-capabilities {
  margin: 0;
  font-variant-numeric: tabular-nums;
  line-height: 1.6;
}
.endpoint-preview {
  padding: 8px 10px;
  border: 1px dashed var(--line);
  border-radius: 6px;
  font-size: 12.5px;
  overflow-wrap: anywhere;
}
.endpoint-preview code {
  overflow-wrap: anywhere;
  word-break: break-all;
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
