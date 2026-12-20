<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { ArrowRight, WandSparkles } from '@lucide/vue'
import {
  fileData,
  notify,
  post,
  refreshWorks,
  request,
  useLoader,
  usePreference,
  workPath,
} from '../api'
import { taskGroups, defaultChoice, initialChoice, modelStatus, usageNotice } from '../taskModels'
import {
  coverModelKey,
  followsCoverDefault,
  inputCount,
  summaryConsent,
  summaryProgress,
  summaryRetries,
  summaryTransfer,
} from '../cover'
import { protocolInfo, refreshNotice } from '../profiles'
import { finished, job, running, startJob } from '../jobs'
import CoverArt from '../components/CoverArt.vue'
import CoverGallery from '../components/CoverGallery.vue'
import TaskModel from '../components/TaskModel.vue'
import CoverReferences from '../components/CoverReferences.vue'
import LoadingState from '../components/LoadingState.vue'

const props = defineProps({ work: { type: String, required: true } })
const stages = ['整书总结', '封面设计', '选用与修改']
const stage = ref(0)
const heading = ref(null)
function revealTop() {
  nextTick(() => heading.value?.scrollIntoView({ block: 'nearest' }))
}
watch(stage, revealTop)
const endpoint = computed(() => workPath(props.work, '/cover'))
const record = shallowRef(null)
const credentials = shallowRef(null)
const groups = computed(() => (credentials.value ? taskGroups(credentials.value) : []))
const roles = ['summary', 'image']
const defaultMarkers = Object.fromEntries(
  roles.map((kind) => [
    kind,
    usePreference('cover.' + kind + 'Default', '', { scope: () => props.work }),
  ]),
)
const form = ref(null)
const baseline = ref('')
const current = ref('')
const notes = ref({})
const { busy, error, load } = useLoader()
const posting = ref(false)
const refreshingId = ref('')
const conflict = ref('')
const dirty = computed(() => !!form.value && JSON.stringify(form.value) !== baseline.value)
const references = computed(() => record.value.assets.filter((asset) => asset.kind !== 'generated'))
const candidates = computed(() => record.value.assets.filter((asset) => asset.kind !== 'genre'))
const official = computed(() => candidates.value.find((a) => a.id === record.value.selected_id))
const coverJob = (meta) =>
  meta?.work === props.work && ['cover-summary', 'cover-image'].includes(meta.kind)
const processing = computed(() => running.value && coverJob(job.current))
const locked = computed(() => busy.value || posting.value || processing.value)
const canSummarize = computed(() => !status('summary').error)
const hasDescription = computed(() => !!(form.value.summary.trim() || form.value.brief.trim()))
const canGenerate = computed(() => hasDescription.value && !status('image').error)

function group(kind) {
  return groups.value.find((g) => g.id === form.value.settings[kind].profile_id)
}
function status(kind, source) {
  return modelStatus(group(kind), form.value.settings[kind], kind, inputCount(references.value, source))
}

// An estimate belongs to a specific profile and model. Keep it separate from the saved draft.
const estimate = shallowRef(null)
const preview = computed(() => estimate.value || record.value)
const resumable = computed(() => !!estimate.value?.plan?.completed)
const estimateFor = (choice, signal) =>
  request(endpoint.value + '?' + new URLSearchParams(choice), { signal })
// Refreshing the catalog can change token limits without changing the selected model.
const estimateInputs = [record, () => form.value?.settings.summary, () => credentials.value?.version]
watch(estimateInputs, async ([data, choice], [previous], cleanup) => {
  estimate.value = null
  if (!data || !canSummarize.value) return
  const saved = data.settings?.summary
  if (previous !== data && saved?.profile_id === choice.profile_id && saved.model === choice.model) {
    estimate.value = data
    return
  }
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const latest = await estimateFor(choice, controller.signal)
    if (!controller.signal.aborted && !estimate.value && latest.version === data.version)
      estimate.value = latest
  } catch {
    // Recheck before confirmation even when the preview was unavailable.
  }
})

const unsaved = computed(() => dirty.value || Object.values(notes.value).some((v) => v.trim()))
function beforeExit(event) {
  if (!posting.value && !unsaved.value) return
  event.preventDefault()
  event.returnValue = ''
}
onMounted(() => window.addEventListener('beforeunload', beforeExit))
onUnmounted(() => window.removeEventListener('beforeunload', beforeExit))
function canLeave() {
  if (posting.value) {
    notify('正在处理请求，请稍后再切换。', 'error')
    return false
  }
  return !unsaved.value || window.confirm('离开后，未保存的更改和未提交的修改要求将丢失。确定离开吗？')
}
onBeforeRouteLeave(canLeave)
onBeforeRouteUpdate(canLeave)

function apply(data) {
  record.value = data
  const settings = {}
  const following = {}
  for (const kind of roles) {
    const saved = data.settings?.[kind]
    const suggested = initialChoice(groups.value, credentials.value.active_id, saved, kind)
    const active = defaultChoice(groups.value, kind)
    const marker = defaultMarkers[kind]
    following[kind] = followsCoverDefault(saved, marker.value, kind, suggested, active)
    if (marker.value && marker.value !== coverModelKey(saved)) marker.value = ''
    settings[kind] = following[kind] ? active : suggested
  }
  form.value = { settings, following, summary: data.summary || '', brief: data.brief || '' }
  baseline.value = JSON.stringify(form.value)
  conflict.value = ''
  if (!candidates.value.some((asset) => asset.id === current.value))
    current.value = official.value?.id || candidates.value.at(-1)?.id || ''
}

async function refresh(result) {
  const previous = new Set(record.value?.assets.map((a) => a.id))
  await load(
    (signal) =>
      Promise.all([
        request(endpoint.value, { signal }),
        request('/api/settings/credentials', { signal }),
      ]),
    ([data, profiles]) => {
      credentials.value = profiles
      apply(data)
      if (result?.state !== 'done') return
      if (result.kind === 'cover-image') {
        const created = candidates.value.find((a) => a.kind === 'generated' && !previous.has(a.id))
        if (created) {
          current.value = created.id
          delete notes.value[created.source_id]
          if (stage.value === 2) revealTop()
          stage.value = 2
        }
      } else stage.value = 0
    },
  )
}

function reload() {
  if (!dirty.value || window.confirm('重新载入将放弃尚未保存的模型和文字更改，继续吗？')) refresh()
}

watch(
  () => props.work,
  () => {
    stage.value = 0
    record.value = null
    form.value = null
    notes.value = {}
    current.value = ''
    refresh()
  },
  { immediate: true },
)

let submitted = false
watch(finished, (meta) => {
  if (!coverJob(meta)) return
  if (!submitted && dirty.value) {
    conflict.value = '封面任务已结束。请先复制未保存的文字，再重新载入。'
  } else refresh(meta)
  submitted = false
})

function selectModel(kind, choice, following = false) {
  form.value.settings[kind] = choice
  form.value.following[kind] = following
}

// Save the local preference only after the server accepted this version.
function rememberModels() {
  for (const kind of roles) {
    const key = coverModelKey(form.value.settings[kind])
    if (key) defaultMarkers[kind].value = form.value.following[kind] ? key : ''
  }
}

function payload() {
  const { summary, brief, settings } = form.value
  return {
    summary,
    brief,
    settings: Object.fromEntries(
      Object.entries(settings).filter(([, choice]) => choice.profile_id && choice.model),
    ),
  }
}

async function write(task) {
  if (locked.value) return
  posting.value = true
  try {
    await task()
  } catch (e) {
    if (e.status === 409) conflict.value = e.message
    notify(e.message, 'error')
  } finally {
    posting.value = false
  }
}
const update = (action, fields) =>
  post(endpoint.value, { action, version: record.value.version, ...fields })
function refreshModels(id) {
  if (running.value) return notify('请等当前任务结束后再拉取模型列表。', 'error')
  write(async () => {
    refreshingId.value = id
    try {
      const result = await post('/api/settings/credentials/refresh', {
        id,
        version: credentials.value.version,
      })
      // Update the options in place without reloading the book or resetting its draft.
      credentials.value = result.status
      for (const kind of roles) {
        if (form.value.following[kind]) form.value.settings[kind] = defaultChoice(groups.value, kind)
      }
      notify(refreshNotice(result))
    } finally {
      refreshingId.value = ''
    }
  })
}
function save() {
  write(async () => {
    const data = await update('save', payload())
    rememberModels()
    apply(data)
    notify('本书封面设置和文字已保存')
  })
}
function upload(kind, files) {
  write(async () => {
    if (references.value.length + files.length > 6)
      throw new Error('两类参考图合计最多 6 张，请减少上传数量。')
    for (const file of files) {
      if (
        !['image/jpeg', 'image/png', 'image/webp'].includes(file.type) ||
        !file.size ||
        file.size > 10 * 1024 * 1024
      )
        throw new Error('请上传 10 MiB 以内的 JPG、PNG 或 WebP 图片。')
    }
    for (const file of files) {
      record.value = await update('upload', { kind, name: file.name, data: await fileData(file) })
      if (!current.value) current.value = candidates.value.at(-1)?.id || ''
    }
  })
}
function removeAsset(asset) {
  if (!window.confirm('确定删除参考图「' + asset.name + '」？已经生成的版本会保留。')) return
  write(async () => {
    record.value = await update('remove', { id: asset.id })
    delete notes.value[asset.id]
    if (current.value === asset.id)
      current.value = official.value?.id || candidates.value.at(-1)?.id || ''
  })
}
function choose(asset) {
  write(async () => {
    record.value = await update('select', { id: asset.id })
    refreshWorks()
    notify('已设为本书正式封面')
  })
}

function launch(action, source) {
  if (running.value) return
  write(async () => {
    const summary = action === 'summarize'
    const kind = summary ? 'summary' : 'image'
    const validation = status(kind, source)
    if (validation.error) throw new Error(validation.error)
    const choice = form.value.settings[kind]
    const service = group(kind)
    let sourceVersion, completed, message
    if (summary) {
      const latest = await estimateFor(choice)
      if (latest.version !== record.value.version) {
        conflict.value = '本书封面已更改，请重新载入后再试。'
        return
      }
      estimate.value = latest
      const plan = latest.plan
      if (!plan) throw new Error(latest.plan_error || '当前没有可供总结的原文。')
      sourceVersion = plan.version
      completed = plan.completed ?? 0
      message = summaryConsent(props.work, plan)
    } else {
      const genres = references.value.filter((a) => a.kind === 'genre').length
      message =
        '将发送书名、全书总结、美术描述、同品类封面 ' +
        genres +
        ' 张和同内容原图 ' +
        (references.value.length - genres) +
        ' 张' +
        (source?.kind === 'content'
          ? '（含所选底图），以及修改要求'
          : source
            ? '，以及所选底图和修改要求'
            : '') +
        '。新图会保留在历史中，正式封面不变。'
      if (protocolInfo(service.protocol).subscription) message += '实际生图模型由服务选择。'
    }
    if (
      !window.confirm(
        service.name +
          ' · ' +
          choice.model +
          '\n' +
          service.recipient +
          '\n\n' +
          message +
          '\n\n' +
          usageNotice(service) +
          '确定发送并生成吗？',
      )
    )
      return
    submitted = true
    try {
      const started = await startJob(props.work, 'cover', {
        ...payload(),
        action,
        version: record.value.version,
        profile_version: credentials.value.version,
        source_version: sourceVersion,
        completed,
        source_id: source?.id || '',
        instruction: source ? notes.value[source.id].trim() : '',
        consent: true,
      })
      if (started) {
        rememberModels()
        baseline.value = JSON.stringify(form.value)
      } else submitted = false
    } catch (e) {
      submitted = false
      throw e
    }
  })
}
</script>

<template>
  <section class="cover-studio stack">
    <header ref="heading" class="row wrap between">
      <div class="flex">
        <span class="eyebrow">{{ work }}</span>
        <h1>封面工作台</h1>
      </div>
      <button v-if="dirty" :disabled="locked" @click="save">保存更改</button>
    </header>
    <LoadingState v-if="!record" :error="error" @retry="refresh()" />
    <template v-else>
      <nav aria-label="封面制作步骤">
        <button
          v-for="(name, i) of stages"
          :key="name"
          :aria-label="name"
          :aria-current="stage === i ? 'step' : null"
          @click="stage = i"
        >
          <span aria-hidden="true">{{ i + 1 }}</span>{{ name }}
        </button>
      </nav>
      <div v-if="conflict || error" class="alert row wrap between" role="alert">
        <p class="flex">{{ conflict || error }}</p>
        <button :disabled="locked" @click="reload">重新载入</button>
      </div>
      <p v-if="processing" class="accent" role="status">
        正在{{
          job.current.kind === 'cover-summary' ? '生成全书总结' : '制作新封面'
        }}，完成后将自动更新。
      </p>
      <p v-if="preview.stale && preview.plan" class="warn">原文有更新，请核对全书总结和美术描述。</p>
      <div v-if="stage === 0" class="workspace-grid">
        <CoverArt
          :work="work"
          :selected="official"
          :plan="preview.plan"
          :plan-error="preview.plan_error"
        />
        <section class="stack card section">
          <div class="stack tight">
            <h2>提炼故事与视觉线索</h2>
            <p class="muted">根据全书原文生成总结和美术描述，也可以手动填写。</p>
          </div>
          <TaskModel
            :model-value="form.settings.summary"
            :following="form.following.summary"
            @update:model-value="selectModel('summary', $event)"
            @default="selectModel('summary', $event, true)"
            kind="summary"
            :groups="groups"
            :disabled="locked"
            :refreshing-id="refreshingId"
            @refresh="refreshModels"
          />
          <div v-if="estimate?.plan && !processing" class="stack tight" role="status">
            <strong :class="{ accent: estimate.plan.completed }">{{
              summaryProgress(estimate.plan)
            }}</strong>
            <small>{{ summaryRetries }}</small>
          </div>
          <label>
            <span class="row between"
              >全书总结 <small>{{ form.summary.length }} / 12000</small></span
            >
            <textarea
              v-model="form.summary"
              :disabled="locked"
              aria-label="全书总结"
              rows="8"
              maxlength="12000"
              placeholder="描述故事发生的时代、主角的外貌、关键场景和整体氛围…"
            />
          </label>
          <small v-if="!processing">
            {{ summaryTransfer(estimate?.plan)
            }}{{ usageNotice(group('summary')) }}新结果会替换本书的总结和美术描述。
          </small>
          <div class="row wrap between actions">
            <button
              :class="{ primary: resumable || !form.summary.trim() }"
              :disabled="locked || running || !canSummarize"
              @click="launch('summarize')"
            >
              <WandSparkles />{{ resumable ? '继续生成全书总结' : '生成全书总结' }}
            </button>
            <button v-if="form.summary.trim()" :class="{ primary: !resumable }" @click="stage = 1">
              继续设计<ArrowRight />
            </button>
          </div>
        </section>
      </div>
      <div v-else-if="stage === 1" class="workspace-grid">
        <CoverReferences
          :images="references"
          :selected-id="record.selected_id"
          :disabled="locked"
          @upload="upload"
          @remove="removeAsset"
        />
        <section class="stack card section">
          <div class="stack tight">
            <h2>设计新封面</h2>
            <p class="muted">默认生成竖版封面，留出书名空间。如需排字，请写明文字和位置。</p>
          </div>
          <TaskModel
            :model-value="form.settings.image"
            :following="form.following.image"
            @update:model-value="selectModel('image', $event)"
            @default="selectModel('image', $event, true)"
            kind="image"
            :groups="groups"
            :image-count="references.length"
            :disabled="locked"
            :refreshing-id="refreshingId"
            @refresh="refreshModels"
          />
          <label>
            <span class="row between"
              >美术描述 <small>{{ form.brief.length }} / 6000</small></span
            >
            <textarea
              v-model="form.brief"
              aria-label="美术描述"
              :disabled="locked"
              rows="7"
              maxlength="6000"
              placeholder="例如，水墨风的江南夜雨，主角背对读者，远处有一盏暖黄色的灯。上方留白用于书名。"
            />
          </label>
          <small v-if="!hasDescription" class="warn">请填写美术描述，或在第一步填写全书总结。</small>
          <small v-else>将发送书名、总结、美术描述和全部参考图。{{ usageNotice(group('image')) }}</small>
          <div class="row">
            <button
              class="primary"
              :disabled="locked || running || !canGenerate"
              @click="launch('generate')"
            >
              <WandSparkles />生成封面
            </button>
          </div>
        </section>
      </div>
      <CoverGallery
        v-else
        :items="candidates"
        :references="references"
        :groups="groups"
        :selected-id="record.selected_id"
        :busy="locked || running"
        :locked="locked"
        :refreshing-id="refreshingId"
        v-model:current="current"
        :choice="form.settings.image"
        :following="form.following.image"
        @update:choice="selectModel('image', $event)"
        @default="selectModel('image', $event, true)"
        v-model:notes="notes"
        @select="choose"
        @refresh="refreshModels"
        @revise="(asset) => launch('generate', asset)"
        @design="stage = 1"
      />
    </template>
  </section>
</template>

<style scoped>
.cover-studio {
  overflow-wrap: anywhere;
  max-width: 1140px;
  margin: 0 auto;
}
nav {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  padding: 5px;
  gap: 4px;
  border-radius: 12px;
  border: 1px solid var(--line);
  background: var(--card);
}
nav button {
  background: transparent;
  border: none;
  color: var(--muted);
  padding: 9px 0;
}
nav button[aria-current] {
  color: var(--accent);
  background: var(--active);
}
nav button span {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border: 1px solid var(--strong);
  border-radius: 50%;
  font-size: 12px;
}
nav button[aria-current] span {
  background: var(--accent);
  color: var(--on-accent);
  border-color: transparent;
}
.workspace-grid {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
  gap: clamp(14px, 2vw, 24px);
}
.workspace-grid > * {
  min-width: 0;
}
.workspace-grid > .card + .card {
  margin-top: 0;
}
textarea {
  line-height: 1.8;
}
@media (max-width: 790px) {
  .workspace-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 540px) {
  nav {
    padding: 3px;
    gap: 2px;
  }
  nav button {
    font-size: 13px;
    gap: 4px;
  }
  nav button span {
    width: 18px;
    height: 18px;
    font-size: 11px;
  }
  .workspace-grid > .section {
    padding: 15px;
  }
}
@media (max-width: 370px) {
  nav button span {
    display: none;
  }
  .actions button {
    width: 100%;
  }
}
</style>
