<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { Plus, RefreshCw } from '@lucide/vue'
import { post, request, useLoader, workPath } from '../api'
import { finished, running } from '../jobs'
import { matchingPlans } from '../planning'
import PlanningTask from './PlanningTask.vue'
import PlanRecord from './PlanRecord.vue'
import PlanEditor from './PlanEditor.vue'

const props = defineProps({ work: String, kind: String, memoryEnabled: Boolean })
const emit = defineEmits(['jump', 'top'])
const path = workPath(props.work, '/planning')
const { busy: reading, load, error } = useLoader()
const data = shallowRef(null)
const writing = ref(false)
const editing = shallowRef(null)
const editor = ref(null)
const status = ref('pending')
const query = ref('')
const message = ref('')
const limit = ref(20)
const busy = computed(() => reading.value || writing.value)
const records = computed(() => (data.value?.items || []).filter((row) => row.kind === props.kind))
const filtered = computed(() => matchingPlans(records.value, status.value, query.value))
watch([status, query], () => (limit.value = 20))
function canLeave() {
  return !writing.value && (!editor.value?.dirty() || confirm('放弃未保存的翻译规划修改？'))
}
defineExpose({ canLeave })
function edit(item) {
  if (!canLeave()) return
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
  if (job.work !== props.work || job.kind !== 'plan-' + props.kind) return
  message.value = {
    done: '规划完成，可按状态查看新建议及已确认的规划。',
    failed: '规划未完成，请点顶栏铃铛查看详情。',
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
      status.value = 'pending'
      query.value = ''
      emit('top')
    }
    message.value = {
      save: '修改已保存，请确认后使用。',
      approve: '已确认，后续翻译将使用适用的指令。',
      reject: item.status === 'approved' ? '已停用。' : '已忽略。',
      restore: '已移回待审核。',
    }[action]
  } catch (e) {
    error.value = e.message
    emit('top')
  } finally {
    writing.value = false
  }
}
</script>

<template>
  <div class="stack">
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
        :key="kind"
        :kind="kind"
        :work="work"
        :version="data?.version"
        :disabled="busy || !data"
        @started="message = ''"
      />
      <div class="row wrap between tight">
        <strong>规划记录 · {{ records.length }}</strong>
        <div class="row tight">
          <button class="small" :disabled="busy || running || !data" @click="edit({ kind })">
            <Plus />新增规划
          </button>
          <button class="icon ghost" aria-label="刷新翻译规划" :disabled="busy" @click="reload">
            <RefreshCw :class="{ spin: reading }" />
          </button>
        </div>
      </div>
      <small v-if="!memoryEnabled" class="warn">本书记忆已暂停，翻译时也会跳过规划。</small>
      <p v-if="message" class="info" role="status">{{ message }}</p>
      <template v-if="records.length">
        <div class="row tight">
          <select v-model="status" aria-label="规划状态">
            <option value="pending">待审核</option>
            <option value="approved">已确认</option>
            <option value="rejected">已忽略</option>
            <option value="">全部状态</option>
          </select>
          <input
            class="flex"
            type="search"
            aria-label="搜索规划"
            v-model="query"
            placeholder="搜索名称、属性或指令"
          />
        </div>
        <PlanRecord
          v-for="item of filtered.slice(0, limit)"
          :key="item.id"
          :item="item"
          :busy="busy || running"
          @edit="edit(item)"
          @change="save($event, item)"
          @jump="$emit('jump', $event)"
        />
        <button v-if="filtered.length > limit" @click="limit += 20">
          显示更多 · 还有 {{ filtered.length - limit }} 条
        </button>
        <small v-if="!filtered.length">没有符合条件的规划。</small>
      </template>
      <small v-else-if="data">暂无记录。可运行分析或手动新增规划。</small>
    </template>
  </div>
</template>
<style scoped>
select {
  width: auto;
}
</style>
