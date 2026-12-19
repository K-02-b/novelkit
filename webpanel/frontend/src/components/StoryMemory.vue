<script setup>
import { computed, defineAsyncComponent, nextTick, ref, shallowRef, watch } from 'vue'
import { LoaderCircle, Plus, RefreshCw } from '@lucide/vue'
import { request, post, workPath, useLoader, usePreference } from '../api'
import { finished, job } from '../jobs'
import { expectedRevisions, keepSelection, kindLabels, versionDraft, visibleAt } from '../story'
import { restoreStoryAnchor, storyAnchor } from '../storyVisit'
import StoryAnalysis from './StoryAnalysis.vue'
import StoryEditor from './StoryEditor.vue'
import StoryIssue from './StoryIssue.vue'
import StoryMap from './StoryMap.vue'
import StoryRecord from './StoryRecord.vue'
import StoryReview from './StoryReview.vue'
import StoryTree from './StoryTree.vue'

const TranslationPlanning = defineAsyncComponent(() => import('./TranslationPlanning.vue'))
const props = defineProps({
  work: String,
  chapter: Object,
  memoryEnabled: Boolean,
  openAnalysis: Boolean,
  openReviews: Boolean,
  openOrganize: Boolean,
  openPlan: String,
  restore: Object,
})
const emit = defineEmits(['saved', 'jump', 'top', 'analyze', 'plan'])
const path = workPath(props.work, '/story')
const { busy: reading, load, error } = useLoader()
const writing = ref(false)
const busy = computed(() => reading.value || writing.value)
const result = shallowRef(null)
const message = ref('')
const panelScope = () => [props.work, props.chapter ? 'chapter' : 'book']
const lastView = usePreference('story.view', 'analysis', {
  scope: panelScope,
  choices: props.chapter
    ? ['analysis', 'queue', 'tree', 'timeline', 'audit', 'preferences']
    : ['analysis', 'queue', 'tree', 'organize', 'plan'],
})
const planKind = usePreference('story.planKind', 'character', {
  scope: () => props.work,
  choices: ['character', 'term'],
})
const panel = ref(null)
const filters = ref(null)
const returning = shallowRef(props.restore)
const view = ref(
  props.restore?.view ??
    (props.openPlan
      ? 'plan'
      : props.openOrganize
        ? 'organize'
        : props.openReviews
          ? 'queue'
          : props.openAnalysis
            ? 'analysis'
            : lastView.value),
)
const planning = ref(null)
const query = ref(props.restore?.query ?? '')
const kind = ref(props.restore?.kind ?? '')
const queueStatus = ref(props.restore?.queueStatus ?? 'pending')
const rejected = computed(() => queueStatus.value === 'rejected')
const at = ref(props.restore?.at ?? props.chapter?.num)
const viewpoint = ref('')
const graph = usePreference('story.graph', false, { scope: () => props.work })
const all = ref(props.restore?.all ?? false)
const selected = ref([])
const savedId = ref(props.restore?.savedId ?? '')
const offset = ref(props.restore?.offset ?? 0)
const limit = ref(props.restore?.limit ?? 20)
const editor = ref(null)
const editing = shallowRef(null)
const issues = computed(() => result.value?.issues || [])
const byId = computed(() => new Map(result.value.items.map((i) => [i.id, i])))
const pending = computed(
  () => result.value?.items.filter((i) => i.status === 'pending' && !i.resolved_by).length || 0,
)
const sections = computed(() => ({
  analysis: '提取剧情记忆',
  queue: '待审核 · ' + pending.value,
  tree: '记忆树',
  timeline: '时间线与关系图',
  audit: '整理记忆 · ' + issues.value.length,
  preferences: '校稿偏好',
}))
const bookSections = computed(() => ({
  analysis: ['逐章分析', '分析'],
  plan: ['翻译规划', '规划'],
  queue: [sections.value.queue, '待审 ' + (pending.value > 99 ? '99+' : pending.value)],
  tree: ['记忆树', '记忆树'],
  organize: ['整理记忆', '整理'],
}))
const effective = computed(() => visibleAt(result.value.items, at.value, result.value.viewpoint))
const items = computed(() => {
  const timeline = view.value === 'timeline'
  const base = timeline && !all.value ? effective.value : result.value.items
  const q = query.value.trim().toLowerCase()
  return base
    .filter((i) => {
      if (i.resolved_by) return false
      if (view.value === 'preferences') return i.kind === 'preference'
      if (timeline ? i.status !== 'approved' : i.status !== (rejected.value ? 'rejected' : 'pending'))
        return false
      if (!timeline && queueStatus.value === 'manual' && i.review?.decision !== 'pending') return false
      if (kind.value && i.kind !== kind.value) return false
      return (
        !q ||
        [i.subject, i.object, i.value, i.quote, i.chapter, i.revealed, ...i.known_by]
          .join(' ')
          .toLowerCase()
          .includes(q)
      )
    })
    .sort(
      (a, b) =>
        Number(b.id === savedId.value) - Number(a.id === savedId.value) ||
        a.revealed - b.revealed ||
        a.chapter - b.chapter ||
        a.paragraph - b.paragraph,
    )
})
const pageSizes = [10, 20, 50]
const pageSize = usePreference('story.pageSize', 20, { scope: panelScope, choices: pageSizes })
function jump(point, id) {
  emit('jump', {
    ...point,
    storyState: {
      view: view.value,
      planState: point.planState,
      tree: point.tree,
      query: query.value,
      kind: kind.value,
      queueStatus: queueStatus.value,
      at: at.value,
      all: all.value,
      offset: offset.value,
      limit: limit.value,
      savedId: savedId.value,
      filters: filters.value?.open,
      selected: selected.value.map((id) => [id, { revision: byId.value.get(id)?.revision }]),
      anchor: storyAnchor(panel.value, id),
    },
  })
}
const page = computed(() => items.value.slice(offset.value, offset.value + pageSize.value))
const valid = computed(() => page.value.filter((i) => !i.stale))
watch([view, query, kind, queueStatus, at, all, pageSize], () => {
  selected.value = []
  offset.value = 0
  limit.value = 20
})
function move(step) {
  offset.value += step * pageSize.value
  selected.value = []
  emit('top')
}
function apply(data, live = false) {
  const snapshot = !result.value && returning.value
  const previous = snapshot
    ? new Map(snapshot.selected)
    : live && selected.value.length
      ? byId.value
      : null
  if (!live || viewpoint.value === result.value?.viewpoint) viewpoint.value = data.viewpoint
  result.value = data
  if (snapshot && view.value !== 'plan') {
    const index = items.value.findIndex((item) => item.id === snapshot.anchor.id)
    if (index >= 0) offset.value = Math.floor(index / pageSize.value) * pageSize.value
    nextTick(() => {
      if (filters.value) filters.value.open = !!snapshot.filters
      restoreStoryAnchor(panel.value, snapshot.anchor)
    })
  }
  if (offset.value && offset.value >= items.value.length)
    offset.value = Math.floor(Math.max(0, items.value.length - 1) / pageSize.value) * pageSize.value
  selected.value = previous
    ? keepSelection(snapshot ? [...previous.keys()] : selected.value, page.value, previous)
    : []
  if (snapshot && selected.value.length < snapshot.selected.length)
    message.value = '部分草稿已变化或不在本页，已取消这些勾选。请核对剩余选择。'
}
function canLeave() {
  if (planning.value) return planning.value.canLeave()
  return !writing.value && (!editor.value?.dirty() || confirm('放弃未保存的剧情记忆修改？'))
}
defineExpose({ canLeave })
function reload() {
  if (!canLeave()) return
  editing.value = null
  message.value = ''
  load((signal) => request(path, { signal }), apply)
}
reload()

// Coalesce progress events. Leave the editor's snapshot and revision intact
// until it closes, then catch up even if the worker has already finished.
const live = useLoader()
const needsRefresh = ref(false)
const following = computed(
  () =>
    job.current?.state === 'running' &&
    job.current.work === props.work &&
    ['observe', 'story-review', 'story-organize'].includes(job.current.kind),
)
watch([following, () => job.log], () => {
  if (following.value) needsRefresh.value = true
})
watch([needsRefresh, busy, editing, live.busy], ([needed, blocked, form, fetching], _, cleanup) => {
  if (!needed || blocked || form || fetching) return
  const timer = setTimeout(
    async () => {
      needsRefresh.value = false
      const before = result.value
      await live.load(
        (signal) => request(path, { signal }),
        (data) => {
          if (busy.value || editing.value) needsRefresh.value = true
          else if (result.value === before && (!following.value || data.version !== before?.version))
            apply(data, true)
        },
      )
      if (live.error.value && !following.value && !error.value) error.value = live.error.value
    },
    following.value ? 350 : 0,
  )
  cleanup(() => clearTimeout(timer))
})
watch(finished, (meta) => {
  if (
    meta.work !== props.work ||
    !['observe', 'translate', 'story-review', 'story-organize'].includes(meta.kind)
  )
    return
  needsRefresh.value = true
  if (writing.value || editing.value) return
  if (meta.kind === 'observe')
    message.value = {
      done: view.value === 'queue' ? '' : '分析完成，请到「待审核」核对草稿。',
      failed: '分析未完成，请点顶栏铃铛查看详情。',
      cancelled: '已停止分析，已完成的章节保留。',
    }[meta.state]
  if (meta.kind === 'story-organize')
    message.value = {
      done: '整理完成。已合并的出处可在「整理记忆」的整理记录中查看或撤销。',
      failed: '整理未完成，请点顶栏铃铛查看详情。',
      cancelled: '已停止整理，可重新估算。',
    }[meta.state]
  if (meta.kind === 'story-review')
    message.value = {
      done: '审核完成，可在「待审核」的审核记录中查看理由或撤销。',
      failed: '审核未完成，请点顶栏铃铛查看详情。已保存的结果保留。',
      cancelled: '已停止审核，已保存的结果保留。',
    }[meta.state]
})
function selectPlan(kind) {
  if (!canLeave()) return
  planKind.value = kind
  lastView.value = 'plan'
  emit('plan', kind)
}
function change(key) {
  if (key === 'plan') {
    if (view.value === key) return
    if (!props.openPlan) return selectPlan(planKind.value)
  }
  if (!canLeave()) return
  returning.value = null
  lastView.value = key
  if ((props.openReviews || props.openOrganize || props.openPlan) && key === 'analysis')
    return emit('analyze')
  view.value = key
  kind.value = ''
  query.value = ''
  queueStatus.value = 'pending'
  all.value = false
  selected.value = []
  editing.value = null
  savedId.value = ''
  if (result.value) error.value = ''
  message.value = ''
  emit('top')
}
function edit(item) {
  if (item?.parent) editing.value = versionDraft(item.parent, props.chapter?.num)
  else if (item)
    editing.value = {
      ...item,
      fixed: !!item.target_id || result.value.items.some((i) => i.target_id === item.id),
    }
  else
    editing.value = {
      kind: 'identity',
      chapter: props.chapter.num,
      paragraph: 1,
      revealed: props.chapter.num,
    }
  message.value = ''
  error.value = ''
  emit('top')
}
async function save(change, note) {
  if (busy.value) return
  const keepPlace = change.ids && !editing.value
  const anchor = keepPlace
    ? storyAnchor(panel.value, change.ids.length === 1 ? change.ids[0] : null)
    : null
  writing.value = true
  error.value = ''
  message.value = ''
  try {
    const expected = expectedRevisions(change, byId.value, editing.value)
    const data = await post(path, { ...change, version: result.value.version, expected })
    savedId.value = editing.value ? change.id || data.items.find((i) => !byId.value.has(i.id))?.id : ''
    apply(data)
    if (editing.value) {
      editing.value = null
      changeViewAfterSave()
    }
    message.value = note
    emit('saved', false)
  } catch (e) {
    error.value = e.message
  } finally {
    writing.value = false
    if (anchor && !error.value) nextTick(() => restoreStoryAnchor(panel.value, anchor))
    else emit('top')
  }
}
function changeViewAfterSave() {
  offset.value = 0
  view.value = 'queue'
  queueStatus.value = 'pending'
  query.value = ''
  kind.value = ''
}
function status(action, ids) {
  const n = ids.length
  const text =
    action === 'approve'
      ? '确认这 ' + n + ' 条记录？匹配时会将其内容随翻译请求发给当前模型。'
      : '将这 ' + n + ' 条记录移到「已忽略」？已确认的记录也会暂停使用。'
  if (action !== 'restore' && !confirm(text)) return
  save(
    { action, ids },
    { approve: '已确认', reject: '已忽略', restore: '已移回待审核' }[action] + ' ' + n + ' 条记录',
  )
}
function learning() {
  const next = !result.value.learning
  if (next && !confirm('开启后将在本地记录本书接下来的人工英文改动，用于提炼偏好。确认开启吗？')) return
  save({ action: 'settings', learning: next }, next ? '已开启校稿学习' : '已停止记录新改动')
}
function clearHistory() {
  if (confirm('清空本书的人工修改学习记录？已生成的偏好和译文会保留，清空后无法恢复。'))
    save({ action: 'clear_history' }, '已清空学习记录')
}
</script>

<template>
  <div ref="panel" class="stack story-memory">
    <div v-if="!editing" class="row tight story-nav">
      <div v-if="!chapter" class="segments continuity-tabs flex" aria-label="全书剧情记忆">
        <button
          v-for="([label, compact], key) in bookSections"
          :key="key"
          :aria-label="label"
          :aria-pressed="view === key"
          :disabled="writing"
          @click="change(key)"
        >
          <span class="full-label">{{ label }}</span>
          <span class="compact-label">{{ compact }}</span>
        </button>
      </div>
      <label v-else class="row flex"
        >功能
        <select
          aria-label="剧情记忆功能"
          class="flex"
          :value="view"
          :disabled="writing"
          @change="change($event.target.value)"
        >
          <option v-for="(label, key) in sections" :key="key" :value="key">{{ label }}</option>
        </select>
      </label>
      <button
        v-if="chapter || !['analysis', 'plan'].includes(view)"
        class="icon ghost"
        :disabled="busy"
        aria-label="刷新剧情记忆"
        @click="reload"
      >
        <RefreshCw :class="{ spin: reading }" />
      </button>
    </div>
    <TranslationPlanning
      v-if="view === 'plan'"
      ref="planning"
      :work="work"
      :kind="returning?.planState?.kind || openPlan || planKind"
      :restore="returning?.planState"
      :memory-enabled="memoryEnabled"
      @plan="selectPlan"
      @top="$emit('top')"
      @jump="jump"
    />
    <p role="alert" v-else-if="error" class="alert">
      {{ error }} <button class="small" :disabled="busy" @click="reload">重新加载</button>
    </p>
    <p role="status" v-else-if="message" class="info">{{ message }}</p>
    <p v-if="view !== 'plan' && !result && reading" role="status" class="row tight">
      <LoaderCircle class="spin" />正在核对剧情记忆…
    </p>
    <template v-if="view !== 'plan' && result">
      <StoryEditor
        v-if="editing"
        ref="editor"
        :work="work"
        :item="editing"
        :busy="busy"
        @cancel="change(view)"
        @save="save($event, '已保存草稿，请核对后确认使用')"
      />
      <template v-else>
        <small v-if="!memoryEnabled" class="warn"
          >已在翻译选项暂停本书记忆，剧情和翻译偏好也会暂停使用。</small
        >
        <small
          v-if="chapter && view === 'analysis' && !message && (pending || issues.length)"
          class="accent"
          >本书有 {{ pending }} 条待审核，{{ issues.length }} 条整理提示。切换上方功能即可查看。</small
        >
        <StoryAnalysis
          v-if="view === 'analysis'"
          :work="work"
          :chapter="chapter?.num"
          @started="message = ''"
        />
        <StoryReview
          v-else-if="view === 'organize'"
          organize
          :open-reviews="openOrganize"
          :work="work"
          :story="result"
          :selected="[]"
          :disabled="busy"
          @started="message = ''"
          @undo="save({ action: 'undo_review', batch_id: $event }, '已撤销本批整理，恢复原记忆。')"
        />
        <StoryTree
          v-else-if="view === 'tree'"
          :work="work"
          :tree="result.tree"
          :restore="returning?.tree"
          :by-id="byId"
          :busy="busy"
          @change="status"
          @edit="edit"
          @jump="jump"
        />
        <div v-else-if="view === 'audit'" class="stack tight">
          <strong>记忆整理 · {{ issues.length }} 条提示</strong>
          <small
            >在本地核对原文、记忆卡与剧情记录，查找重复、冲突和失效的依据。先核对出处，再调整日期、别名或停用旧记录。</small
          >
          <p v-if="!issues.length" class="pair muted">暂未发现需要整理的记录。</p>
          <StoryIssue
            v-for="issue in issues.slice(0, limit)"
            :key="issue.kind + issue.ids.join('-')"
            :issue="issue"
            :by-id="byId"
            :busy="busy"
            @change="status"
            @edit="edit"
            @jump="jump"
          />
          <button v-if="issues.length > limit" @click="limit += 20">
            更多提示 · 还有 {{ issues.length - limit }} 条
          </button>
        </div>
        <template v-else>
          <div v-if="view === 'queue'" class="stack tight">
            <div class="row wrap between tight">
              <strong>{{
                { rejected: '已忽略', pending: '核对草稿', manual: '需人工复核' }[queueStatus]
              }}</strong>
              <button v-if="chapter" class="small" :disabled="busy" @click="edit()">
                <Plus />新增剧情记忆
              </button>
            </div>
            <small v-if="following" role="status"
              >任务运行中，列表自动刷新。可以随时处理草稿，人工决定优先。</small
            >
            <small v-else>这里列出全书记录，可能包含后文。核对名称、原句和读者知晓章后再确认。</small>
            <small v-if="result.recheck_chapters?.length" class="accent">
              前文记忆有变，{{ result.recheck_chapters.length }}
              章受影响。可在逐章分析里勾选「复核受影响章节」。
            </small>
            <StoryReview
              :open-reviews="openReviews"
              :work="work"
              :story="result"
              :selected="selected"
              :had-selection="!!returning?.selected.length"
              :disabled="busy"
              @started="message = ''"
              @undo="save({ action: 'undo_review', batch_id: $event }, '已撤销本批 AI 审核。')"
            />
          </div>
          <div v-else-if="view === 'timeline'" class="stack tight">
            <label class="row tight"
              >显示
              <select
                class="flex"
                aria-label="时间线显示"
                :value="graph ? 'graph' : 'timeline'"
                @change="graph = $event.target.value === 'graph'"
              >
                <option value="timeline">按章查看</option>
                <option value="graph">关系图</option>
              </select>
            </label>
            <div class="story-controls">
              <label
                >查看章号<input
                  v-model.number="at"
                  type="number"
                  min="0"
                  max="999999999"
                  :disabled="!graph && all"
              /></label>
              <label
                >本书翻译视角<input
                  v-model.trim="viewpoint"
                  placeholder="留空不使用限定记录"
                  maxlength="32"
              /></label>
              <button
                class="small"
                v-if="viewpoint !== result.viewpoint"
                :disabled="busy"
                @click="save({ action: 'settings', viewpoint }, '已保存翻译视角')"
              >
                保存视角
              </button>
            </div>
            <small
              >当前视角 ·
              {{
                result.viewpoint || '未指定'
              }}。保存后影响本书翻译。设置视角时会按角色获知章和知情人筛选，留空则按读者知晓章查看不限人物的记录。核对悬念时请同时将跨章检索设为「只查前文」。</small
            >
            <label v-if="!graph" class="check"
              ><input v-model="all" type="checkbox" />包含失效和后文（查看全部已确认记录）</label
            >
          </div>
          <div v-else-if="view === 'preferences'" class="stack tight">
            <strong>学习校稿偏好 · {{ result.learning ? '已开启' : '已关闭' }}</strong>
            <p class="tip">
              开启后，在本地记录本书最近 500
              条英文手改。在不同段落至少两次改成相同表达时，生成待审偏好。仅比较段落数不变的改动，不调用模型。
            </p>
            <div class="row wrap tight">
              <button class="small" :disabled="busy" @click="learning">
                {{ result.learning ? '关闭校稿学习' : '开启校稿学习' }}
              </button>
              <details>
                <summary>管理学习记录</summary>
                <button class="small ghost danger" :disabled="busy" @click="clearHistory">
                  清空学习记录
                </button>
              </details>
            </div>
            <small>关闭或清空不会移除已生成的偏好。可逐条停用，或在编辑时填写适用人物和情形。</small>
          </div>
          <StoryMap v-if="view === 'timeline' && graph" :items="effective" @jump="jump" />
          <div v-else class="stack tight">
            <details ref="filters" v-if="view !== 'preferences'">
              <summary>
                搜索与筛选 {{ query || kind || queueStatus !== 'pending' ? '· 已筛选' : '' }}
              </summary>
              <div class="row tight wrap">
                <input
                  class="flex"
                  type="search"
                  v-model="query"
                  aria-label="搜索剧情记忆"
                  placeholder="搜索人物、原句或章号"
                />
                <select v-if="view === 'queue'" aria-label="审核状态" v-model="queueStatus">
                  <option value="pending">待审核</option>
                  <option value="manual">需人工复核</option>
                  <option value="rejected">已忽略</option>
                </select>
                <select v-model="kind" aria-label="剧情记忆类别">
                  <option value="">全部类别</option>
                  <option v-for="(label, key) in kindLabels" :key="key" :value="key">{{ label }}</option>
                </select>
              </div>
            </details>
            <div v-if="view === 'queue' && !rejected && page.length" class="row wrap tight batch">
              <label class="check"
                ><input
                  type="checkbox"
                  :checked="!!selected.length && selected.length === valid.length"
                  :indeterminate="selected.length > 0 && selected.length < valid.length"
                  :disabled="!valid.length || busy"
                  @change="selected = $event.target.checked ? valid.map((i) => i.id) : []"
                />全选当前页</label
              >
              <small>{{
                selected.length ? '已选 ' + selected.length + ' 条' : '共 ' + items.length + ' 条'
              }}</small>
              <button
                class="small primary"
                v-if="selected.length"
                :disabled="busy"
                @click="status('approve', selected)"
              >
                确认所选
              </button>
              <button
                class="small"
                v-if="selected.length"
                :disabled="busy"
                @click="status('reject', selected)"
              >
                忽略所选
              </button>
            </div>
            <small v-else-if="items.length">共 {{ items.length }} 条</small>
            <p class="pair muted" v-if="!items.length">
              {{
                view === 'preferences'
                  ? '尚无偏好记录。'
                  : view === 'timeline'
                    ? '没有符合条件的已确认记录。'
                    : '暂无符合条件的草稿。'
              }}
            </p>
            <StoryRecord
              v-for="item in page"
              :key="item.id"
              :batch="!!selected.length"
              :target="byId.get(item.target_id)"
              :bounded="view === 'timeline' && !all"
              :item="item"
              :busy="busy"
              @jump="jump($event, item.id)"
              @change="status"
              @edit="edit"
            >
              <input
                v-if="view === 'queue' && !rejected"
                type="checkbox"
                v-model="selected"
                :value="item.id"
                :aria-label="'选择草稿 ' + (item.subject || item.value)"
                :disabled="busy || item.stale"
              />
            </StoryRecord>
            <div v-if="items.length > pageSizes[0]" class="row between wrap tight">
              <select v-model.number="pageSize" aria-label="剧情记忆每页条数" :disabled="busy">
                <option v-for="n in pageSizes" :key="n" :value="n">每页 {{ n }} 条</option>
              </select>
              <button class="small" :disabled="busy || !offset" @click="move(-1)">上一页</button>
              <small>{{ offset + 1 }}–{{ offset + page.length }} / {{ items.length }}</small>
              <button
                class="small"
                :disabled="busy || offset + pageSize >= items.length"
                @click="move(1)"
              >
                下一页
              </button>
            </div>
          </div>
        </template>
      </template>
    </template>
  </div>
</template>

<style scoped>
.story-nav {
  border-bottom: 1px solid var(--line);
  padding-bottom: 12px;
}
.story-nav .continuity-tabs button {
  min-width: 0;
  white-space: normal;
  overflow-wrap: anywhere;
}
.story-nav label {
  white-space: nowrap;
}
.story-nav .compact-label {
  display: none;
}
@media (max-width: 560px) {
  .story-nav .full-label {
    display: none;
  }
  .story-nav .compact-label {
    display: inline;
  }
}
.story-memory summary {
  font-size: 13px;
  color: var(--muted);
}
.story-memory details[open] > summary {
  margin-bottom: 8px;
}
.story-controls {
  display: grid;
  align-items: end;
  grid-template-columns: minmax(85px, 1fr) minmax(0, 2fr) auto;
  gap: 8px;
}
.story-controls button {
  min-height: 40px;
}
.batch {
  position: sticky;
  top: 0;
  background: var(--card);
  border-bottom: 1px solid var(--line);
  padding: 8px 0;
  z-index: 1;
}
@media (max-width: 480px) {
  .story-controls {
    grid-template-columns: minmax(0, 1fr) minmax(0, 2fr);
  }
  .story-controls button {
    grid-column: span 2;
    min-height: 32px;
  }
}
</style>
