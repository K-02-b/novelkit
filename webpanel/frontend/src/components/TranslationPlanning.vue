<script setup>
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Plus, RefreshCw, LoaderCircle, ListChecks } from '@lucide/vue'
import { post, request, useLoader, workPath, usePreference } from '../api'
import { finished, running, job, cancelJob } from '../jobs'
import { planningNames } from '../planning'
import { usePlanSelection } from '../usePlanSelection'
import { storyAnchor, restoreStoryAnchor } from '../storyVisit'
import PlanningTask from './PlanningTask.vue'
import ReviewFilters from './ReviewFilters.vue'
import ReviewMode from './ReviewMode.vue'
import ReviewActions from './ReviewActions.vue'
import ReviewSelection from './ReviewSelection.vue'
import PlanReview from './PlanReview.vue'
import PlanReviewHistory from './PlanReviewHistory.vue'
import PlanRecord from './PlanRecord.vue'
import PlanEditor from './PlanEditor.vue'

const props = defineProps({
  work: String,
  kind: String,
  review: Boolean,
  memoryEnabled: Boolean,
  restore: Object,
})
const emit = defineEmits(['jump', 'top', 'review'])
const path = workPath(props.work, '/planning')
const { busy: reading, load, error } = useLoader()
const data = shallowRef(null)
const writing = ref(false)
const editing = shallowRef(null)
const editor = ref(null)
const message = ref('')
const filters = ref(null)
const panel = ref(null)
const busy = computed(() => reading.value || writing.value)
const records = computed(() => (data.value?.items || []).filter((row) => row.kind === props.kind))
const totalPending = computed(() => records.value.filter((record) => record.status === 'pending').length)
const scope = () => [props.work, props.kind]
const preferredStatus = usePreference('planning.status', 'pending', {
  scope,
  choices: ['pending', 'manual', 'approved', 'rejected', ''],
})
const pageSizes = [10, 20, 50]
const pageSize = usePreference('planning.pageSize', 20, { scope, choices: pageSizes })
const {
  status,
  query,
  offset,
  open,
  selected,
  filtered,
  page,
  pending,
  onPage,
  checked,
  ids,
  selectionSnapshot,
  restoreSelection,
  togglePage,
  toggleAll,
} = usePlanSelection(records, pageSize)
const route = useRoute()
const saved =
  props.restore?.work === props.work && props.restore.kind === props.kind ? props.restore : null
const active = computed(
  () =>
    running.value &&
    job.current?.work === props.work &&
    ['plan-review-' + props.kind, 'plan-' + props.kind].includes(job.current.kind),
)
const historyFocus = !saved && !!route.query.planReview
const resuming = ref(false)
const reviewMode = ref('manual')
open.value = props.review
watch(open, (expanded) => {
  if (!expanded) {
    reviewMode.value = 'manual'
    resuming.value = false
  }
})
if (saved) {
  status.value = saved.status
  query.value = saved.query
  pageSize.value = saved.pageSize
  open.value = saved.open
  reviewMode.value = saved.mode
  watch(data, restoreView, { once: true, flush: 'post' })
} else if (historyFocus) {
  open.value = true
  watch(data, () => filters.value?.scrollIntoView({ block: 'start' }), { once: true, flush: 'post' })
} else if (!route.query.task && !props.review) status.value = preferredStatus.value

function jump(id, point, button) {
  emit('jump', {
    number: point.chapter,
    paragraph: point.paragraph,
    planState: {
      work: props.work,
      kind: props.kind,
      status: status.value,
      query: query.value,
      pageSize: pageSize.value,
      offset: offset.value,
      open: open.value,
      mode: reviewMode.value,
      selected: selectionSnapshot(),
      anchor: storyAnchor(panel.value, id),
      link: button.dataset.link,
      top: button.getBoundingClientRect().top,
    },
  })
}

function restoreView() {
  if (props.kind !== saved.kind) return
  const index = filtered.value.findIndex((row) => row.id === saved.anchor.id)
  const fallback = Math.min(saved.offset, Math.max(0, filtered.value.length - 1))
  offset.value = Math.floor((index < 0 ? fallback : index) / pageSize.value) * pageSize.value
  restoreSelection(saved.selected)
  if (ids.value.length < saved.selected.length)
    message.value = '部分规划已变化，已取消这些勾选。请核对剩余选择。'
  nextTick(() => {
    const link = panel.value?.querySelector(
      `[data-story-id="${saved.anchor.id}"] [data-link="${saved.link}"]`,
    )
    if (!link) return restoreStoryAnchor(panel.value, saved.anchor)
    link.closest('details').open = true
    link.focus({ preventScroll: true })
    window.scrollBy(0, link.getBoundingClientRect().top - saved.top)
  })
}

const skipped = computed(() => {
  if (!data.value?.batch?.skipped.length) return []
  const names = new Map(records.value.map((row) => [row.id, row.entity + ' · ' + row.attribute]))
  return data.value.batch.skipped
    .filter(({ id }) => names.has(id))
    .map(({ id, reason }) => ({ id, name: names.get(id), reason }))
})
function move(step) {
  offset.value += step * pageSize.value
  filters.value?.scrollIntoView({ block: 'start' })
}
async function batch(decision) {
  if (!open.value || resuming.value || !data.value || !ids.value.length || busy.value || running.value)
    return
  const approve = decision === 'approve'
  const label = approve ? '确认' : '忽略'
  const effect = approve
    ? '通过的规划会用于后续翻译。原文依据失效或有冲突的规划会跳过。'
    : '可在「已忽略」中恢复。'
  if (
    !confirm(`《${props.work}》· ${planningNames[props.kind]}
批量${label}已选的 ${ids.value.length} 条待审规划？
${effect}`)
  )
    return
  writing.value = true
  error.value = message.value = ''
  try {
    data.value = await post(path, {
      action: 'batch',
      decision,
      kind: props.kind,
      version: data.value.version,
      ids: ids.value,
    })
    message.value = `已${label} ${data.value.batch.changed} 条。`
    await nextTick()
    filters.value?.scrollIntoView({ block: 'start' })
  } catch (e) {
    error.value = e.message
    emit('top')
  } finally {
    writing.value = false
  }
}
async function undo(run) {
  if (busy.value || running.value || !run.can_undo || run.undone) return
  if (
    !confirm(
      `撤销《${props.work}》本批${planningNames[props.kind]}的全部审核结果？已处理的规划将恢复到审核前，已译正文不变。`,
    )
  )
    return
  writing.value = true
  error.value = message.value = ''
  try {
    data.value = await post(path, {
      action: 'review-undo',
      kind: props.kind,
      run_id: run.id,
      version: data.value.version,
    })
    message.value = '已撤销整批审核，恢复审核前的规划。'
    await nextTick()
    filters.value?.scrollIntoView({ block: 'start' })
  } catch (e) {
    error.value = e.message
    emit('top')
  } finally {
    writing.value = false
  }
}
function canLeave() {
  return !writing.value && (!editor.value?.dirty() || confirm('放弃未保存的翻译规划修改？'))
}
defineExpose({ canLeave })
function edit(item) {
  if (!canLeave()) return
  open.value = props.review && !item
  editing.value = item
  error.value = message.value = ''
  emit('top')
}
function reload() {
  if (editing.value || writing.value) return
  load(
    (signal) => request(path, { signal }),
    (value) => (data.value = value),
  )
}
reload()
watch(finished, (job) => {
  if (job.work !== props.work || !/^plan-(review-)?(character|term)$/.test(job.kind)) return
  // Both agents share the book's revision even when the other tab is open.
  if (!job.kind.endsWith('-' + props.kind)) return reload()
  if (job.kind.startsWith('plan-review-')) {
    message.value = {
      done: '审核完成，可在「审核中心 → 审核记录」中查看理由或撤销整批。',
      failed: '审核未完成，请点顶栏铃铛查看详情。可在「审核中心 → 审核记录」继续未处理的规划。',
      cancelled: '已停止审核，可在「审核中心 → 审核记录」继续未处理的规划。',
    }[job.state]
    return reload()
  }
  message.value = {
    done: '规划完成，可按状态查看新建议及已确认的规划。',
    failed: '规划未完成，请点顶栏铃铛查看详情。已生成的建议可到「审核中心」核对。',
    cancelled: '已停止规划。',
  }[job.state]
  status.value = 'pending'
  query.value = ''
  reload()
})
async function save(action, item, values) {
  if (!data.value || busy.value || running.value) return
  if (
    action === 'reject' &&
    item.status === 'approved' &&
    !confirm('停用后，这条规划将不再参与翻译。可在「已忽略」中恢复。')
  )
    return
  const anchor = values ? null : storyAnchor(panel.value, item.id)
  writing.value = true
  error.value = message.value = ''
  try {
    data.value = await post(path, {
      action,
      version: data.value.version,
      id: item.id,
      ...(values && { kind: props.kind, item: values }),
    })
    if (values) {
      editing.value = null
      open.value = props.review
      status.value = 'pending'
      query.value = ''
      emit('top')
    }
    message.value = {
      save: '修改已保存，请确认后使用。',
      approve:
        props.kind === 'term'
          ? '已确认，后续翻译按章节和语境选用译名。'
          : '已确认，后续翻译将使用适用的指令。',
      reject: item.status === 'approved' ? '已停用。' : '已忽略。',
      restore: '已移回待审核。',
    }[action]
    if (anchor) nextTick(() => restoreStoryAnchor(panel.value, anchor))
  } catch (e) {
    error.value = e.message
    emit('top')
  } finally {
    writing.value = false
  }
}
</script>

<template>
  <div ref="panel" class="stack">
    <p v-if="error" role="alert" class="alert">
      {{ error }}
      <button v-if="!editing" class="small" :disabled="busy" @click="reload">重新载入</button>
    </p>
    <PlanEditor
      v-if="editing"
      ref="editor"
      :item="editing"
      :busy="busy || running"
      @save="save('save', editing, $event)"
      @cancel="edit(null)"
    />
    <template v-else>
      <PlanningTask
        v-if="!review"
        :key="kind"
        :kind="kind"
        :work="work"
        :version="data?.version"
        :disabled="busy || !data"
        @started="message = ''"
      />
      <div v-else-if="active" class="row wrap between info" role="status">
        <span
          ><LoaderCircle class="spin" />正在{{
            job.current.kind.startsWith('plan-review-') ? '审核规划' : '处理规划'
          }}，离开后会继续运行</span
        >
        <button class="small" @click="cancelJob">停止任务</button>
      </div>
      <div class="row wrap between tight">
        <strong>{{ review ? '待审核 · ' + totalPending : '规划记录 · ' + records.length }}</strong>
        <div class="row tight wrap">
          <button
            v-if="!review && records.length"
            class="small"
            :disabled="busy"
            @click="$emit('review')"
          >
            <ListChecks />批量审核
          </button>
          <button class="small" :disabled="busy || running || !data" @click="edit({ kind })">
            <Plus />新增规划
          </button>
          <button class="icon ghost" aria-label="刷新翻译规划" :disabled="busy" @click="reload">
            <RefreshCw :class="{ spin: reading }" />
          </button>
        </div>
      </div>
      <small v-if="!memoryEnabled" class="warn"
        >本书记忆已暂停。翻译仍使用已审定的译名，跳过人物和术语的附加指令。</small
      >
      <div ref="filters" class="filters stack tight">
        <p v-if="message" class="info" role="status">{{ message }}</p>
        <details v-if="skipped.length" class="pair">
          <summary>跳过 {{ skipped.length }} 条 · 查看原因</summary>
          <div class="stack tight">
            <small v-for="row of skipped" :key="row.id">{{ row.name }} · {{ row.reason }}</small>
          </div>
        </details>
        <ReviewFilters
          v-if="records.length"
          :disabled="writing"
          v-model:status="status"
          v-model:query="query"
          @update:status="!review && (preferredStatus = $event)"
          :placeholder="kind === 'term' ? '搜索原词、译名或语境' : '搜索名称、属性或指令'"
        />
      </div>
      <template v-if="records.length">
        <template v-if="open">
          <template v-if="pending.length && !resuming">
            <ReviewMode v-model="reviewMode" :disabled="busy || running" />
            <ReviewSelection
              :checked="checked"
              :on-page="onPage.length"
              :total="pending.length"
              :selected="ids.length"
              :filtered="!!query.trim() || status === 'manual'"
              :disabled="busy || running"
              @page="togglePage"
              @all="toggleAll"
              @clear="selected = new Set()"
            />
            <ReviewActions
              :selected="ids.length"
              :mode="reviewMode"
              :disabled="busy || running"
              @batch="batch"
              @settings="filters.scrollIntoView({ block: 'start' })"
            />
            <div v-if="reviewMode !== 'manual'" class="stack tight">
              <small v-if="!ids.length" role="status" class="warn"
                >请勾选要审核的规划，或点击全选。</small
              >
              <PlanReview
                :key="kind"
                :work="work"
                :kind="kind"
                :mode="reviewMode"
                :version="data.version"
                :ids="ids"
                :disabled="busy"
                @started="message = ''"
              />
            </div>
          </template>
          <small v-else-if="!resuming && (!status || status === 'pending' || status === 'manual')"
            >当前筛选下没有待审规划。</small
          >
          <PlanReviewHistory
            :key="kind"
            :kind="kind"
            :work="work"
            :book="data"
            :disabled="busy"
            :focus="historyFocus"
            v-model:resuming="resuming"
            @undo="undo"
            @started="message = ''"
          />
        </template>
        <PlanRecord
          v-for="item of page"
          :key="item.id"
          :data-story-id="item.id"
          :item="item"
          :busy="busy || running"
          :batch="open && (resuming || !!ids.length)"
          @edit="edit(item)"
          @change="save($event, item)"
          @jump="(point, button) => jump(item.id, point, button)"
        >
          <input
            v-if="open && !resuming && item.status === 'pending'"
            type="checkbox"
            :aria-label="'选择规划 ' + item.entity + ' · ' + item.attribute"
            v-model="selected"
            :value="item.id"
            :disabled="busy || running"
          />
        </PlanRecord>
        <div v-if="filtered.length > pageSizes[0]" class="row wrap tight between">
          <select v-model.number="pageSize" aria-label="规划每页条数" :disabled="busy">
            <option v-for="n in pageSizes" :key="n" :value="n">每页 {{ n }} 条</option>
          </select>
          <button class="small" :disabled="!offset || busy" @click="move(-1)">上一页</button>
          <small>{{ offset + 1 }}–{{ offset + page.length }} / {{ filtered.length }}</small>
          <button
            class="small"
            :disabled="offset + pageSize >= filtered.length || busy"
            @click="move(1)"
          >
            下一页
          </button>
        </div>
        <small v-if="!filtered.length && (!open || ['approved', 'rejected'].includes(status))"
          >没有符合条件的规划。</small
        >
      </template>
      <small v-else-if="data">暂无记录。可运行分析或手动新增规划。</small>
    </template>
  </div>
</template>
<style scoped>
select {
  width: auto;
}
.filters {
  scroll-margin-top: 80px;
}
.filters:empty {
  display: none;
}
</style>
