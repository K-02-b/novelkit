<script setup>
import { computed, ref, watch } from 'vue'
import { ArrowLeft } from '@lucide/vue'
import { request, useLoader, workPath } from '../api'
import { kindLabels, isEdge, operations } from '../story'
import { chapterTitle } from '../book'

const props = defineProps({ work: String, item: Object, busy: Boolean })
const emit = defineEmits(['save', 'cancel'])
const current = props.item
const preference = current.kind === 'preference'
const parent = current.parent
const locked = !!parent || current.fixed
const form = ref({
  ...(parent && { operation: 'update', target_id: parent.id }),
  ...(!preference && { topic: current.topic || '' }),
  subject: current.subject || '',
  value: current.value || '',
  revealed: current.revealed,
  until: current.until ?? '',
  known_by: (current.known_by || []).join('、'),
  ...(!preference && {
    object: current.object || '',
    chapter: current.chapter,
    paragraph: current.paragraph,
    quote: current.quote || '',
    known_from: current.known_from ?? '',
  }),
  ...(!current.id && { kind: current.kind }),
})
const kind = computed(() => (current.id ? current.kind : form.value.kind))
const operation = computed(() => (parent ? form.value.operation : current.operation))
const merge = computed(() => operation.value === 'merge')
const archive = computed(() => operation.value === 'archive')
const firstChapter = parent ? Math.max(parent.chapter, parent.revealed) : 0
const edge = computed(() => isEdge({ kind: kind.value }))
const earliest = computed(() =>
  preference ? current.chapter + 1 : Math.max(form.value.chapter, parent?.revealed ?? 0),
)
const dropCitations = ref(false)
const initial = JSON.stringify(form.value)
defineExpose({ dirty: () => dropCitations.value || JSON.stringify(form.value) !== initial })

const { error, load, busy: reading } = useLoader()
const original = ref([])
const revision = ref('')
const paragraph = computed(() => original.value[form.value.paragraph - 1])
const waiting = computed(() => !preference && (reading.value || !paragraph.value || !revision.value))
watch(
  () => form.value.chapter,
  (n, previous) => {
    original.value = []
    revision.value = ''
    if (preference) return
    if (form.value.revealed === previous) form.value.revealed = earliest.value
    if (parent && parent.known_from != null && form.value.known_from === previous)
      form.value.known_from = Math.max(parent.known_from, form.value.revealed)
    load(
      (signal) =>
        Number.isInteger(n) && n >= 0 && n <= 999999999
          ? request(workPath(props.work, '/text/' + n + '?side=origin'), { signal })
          : { text: '' },
      (data) => {
        revision.value = data.version
        original.value = data.text
          .split(/[\r\n\u2028\u2029]/)
          .map((line) => line.trim())
          .filter(Boolean)
      },
    )
  },
  { immediate: true },
)

function save() {
  if (waiting.value) return
  const values = {
    ...form.value,
    known_by: form.value.known_by
      .split(/[、,，]/)
      .map((name) => name.trim())
      .filter(Boolean),
    until: archive.value || form.value.until === '' ? null : form.value.until,
  }
  if (dropCitations.value) values.citations = []
  if (merge.value) values.value = parent?.value ?? current.value
  if (!preference && !edge.value) values.object = ''
  if (!preference && values.known_from === '') values.known_from = null
  const body = current.id
    ? { action: 'edit', id: current.id, changes: values }
    : { action: 'create', item: values }
  if (!preference) body.chapter_version = revision.value
  emit('save', body)
}
</script>

<template>
  <form @submit.prevent="save">
    <fieldset class="stack" :disabled="busy">
      <div class="row between wrap tight">
        <button type="button" class="small ghost" @click="$emit('cancel')"><ArrowLeft />返回</button>
        <strong>{{ parent ? '新增版本' : item.id ? '编辑' + kindLabels[kind] : '新增剧情记忆' }}</strong>
      </div>
      <div v-if="parent" class="stack tight">
        <p class="tip">上版 · 第 {{ parent.chapter }} 章 · {{ parent.value }}</p>
        <label class="row tight"
          >变更类型
          <select aria-label="变更类型" class="flex" v-model="form.operation">
            <option v-for="key in ['update', 'append', 'archive', 'merge']" :key="key" :value="key">
              {{ operations[key] }}
            </option>
          </select>
        </label>
        <small
          >{{
            {
              update: '写明变化后的状态。旧版本仍可供早期章节使用。',
              append: '填写补充后的完整事实，保留仍然有效的旧信息。',
              archive: '说明事实从何时起失效。确认后旧状态将停止用于后续翻译。',
              merge: '为相同事实补充新的原文出处，保留原有说明。',
            }[form.operation]
          }}
          请引用后续章节或同章更靠后的段落。</small
        >
      </div>
      <div class="fields">
        <label v-if="!item.id && !parent"
          >类别
          <select v-model="form.kind">
            <template v-for="(title, key) in kindLabels" :key="key">
              <option v-if="key !== 'preference'" :value="key">{{ title }}</option>
            </template>
          </select>
        </label>
        <label
          >{{ preference ? '限人物（留空应用于全书）' : '人物或设定名称' }}
          <input
            v-model.trim="form.subject"
            :readonly="locked"
            maxlength="32"
            :required="!preference"
            placeholder="如 九爷"
          />
        </label>
        <label v-if="edge"
          >{{ kind === 'alias' ? '另一个称呼' : '关系对象' }}
          <input
            v-model.trim="form.object"
            :readonly="locked"
            maxlength="32"
            required
            :placeholder="kind === 'alias' ? '如 阿九' : '如 船主'"
          />
        </label>
      </div>
      <label v-if="!preference && (!locked || form.topic)"
        >主题（可选）
        <input
          v-model.trim="form.topic"
          maxlength="32"
          :readonly="locked"
          placeholder="如 职位、魔女契约"
        />
      </label>
      <div v-if="preference" class="pair en">{{ item.before }} → {{ item.after || '删去' }}</div>
      <div v-else class="stack tight">
        <div class="bounds">
          <label
            >来源章号<input
              v-model.number="form.chapter"
              type="number"
              required
              :min="firstChapter"
              max="999999999"
          /></label>
          <label
            >原文段号<input
              v-model.number="form.paragraph"
              type="number"
              required
              :min="parent && form.chapter === parent.chapter ? parent.paragraph + 1 : 1"
              max="999999999"
          /></label>
        </div>
        <label
          >原文引句
          <textarea
            v-model.trim="form.quote"
            rows="2"
            required
            maxlength="240"
            placeholder="从同一段复制原句，包含上面的名称"
          />
        </label>
        <p class="tip" v-if="reading">读取原文…</p>
        <p class="warn" v-else-if="error">{{ error }}</p>
        <div v-else-if="paragraph" class="stack tight">
          <div class="row between wrap tight">
            <small>原文 · 第 {{ form.paragraph }} / {{ original.length }} 段</small>
            <button
              type="button"
              v-if="paragraph.length <= 240"
              class="small"
              @click="form.quote = paragraph"
            >
              引用整段
            </button>
          </div>
          <p class="pair">{{ paragraph }}</p>
          <p class="warn" v-if="form.quote && !paragraph.includes(form.quote)">
            引句与当前段落不符，请重新核对。
          </p>
        </div>
        <small v-else>没有找到这段原文。每个非空行算一段，本章共 {{ original.length }} 段。</small>
      </div>
      <details v-if="current.citations?.length" class="pair" :open="current.stale">
        <summary>补充证据 · {{ current.citations.length }} 处</summary>
        <div class="stack tight">
          <p v-for="(row, index) in current.citations" :key="index">
            <small>{{ chapterTitle(row.chapter) }} · 原文第 {{ row.paragraph }} 段</small><br />
            {{ row.quote }}
          </p>
          <small
            >变更主体、关联对象、主引文或重新绑定失效依据时，补充证据会一并移除。原记录可在历史中查看。</small
          >
          <label class="check">
            <input type="checkbox" v-model="dropCitations" />移除全部补充证据
          </label>
        </div>
      </details>
      <label v-if="!merge"
        >{{ preference ? '翻译偏好和适用情形' : '事实说明' }}
        <textarea
          v-model.trim="form.value"
          rows="2"
          required
          maxlength="240"
          :placeholder="preference ? '如 面对长辈时，保留敬称' : '如 九爷是船主的女儿'"
        />
      </label>
      <p class="pair" v-else-if="!parent">{{ item.value }}</p>
      <div class="stack tight">
        <div class="bounds">
          <label
            >{{ preference ? '开始生效章' : '读者知晓章' }}
            <input
              v-model.number="form.revealed"
              type="number"
              :min="earliest"
              max="999999999"
              required
            />
          </label>
          <label v-if="!archive"
            >结束章（含）
            <input
              v-model.number="form.until"
              type="number"
              :min="form.revealed"
              placeholder="不限"
              max="999999999"
            />
          </label>
        </div>
        <div :class="{ bounds: !preference }">
          <label v-if="!preference"
            >角色获知章（留空同读者）
            <input
              v-model.number="form.known_from"
              type="number"
              :min="form.revealed"
              :max="archive ? 999999999 : form.until || 999999999"
              placeholder="同读者"
            />
          </label>
          <label
            >限定视角人物
            <input v-model.trim="form.known_by" maxlength="660" placeholder="顿号分隔，留空不限" />
          </label>
        </div>
        <small
          >填写人物后，仅在「时间线」设置了对应视角时才会使用这条记录。{{
            preference ? '偏好最早从最后一次改稿的下一章使用。' : ''
          }}</small
        >
      </div>
      <p class="warn" v-if="item.status === 'approved'">
        修改后暂时停用这条记录，请在「待审核」中再次确认。
      </p>
      <div class="row wrap between tight">
        <button type="button" class="ghost" @click="$emit('cancel')">取消</button>
        <button type="submit" class="primary" :disabled="waiting">保存为待审核</button>
      </div>
    </fieldset>
  </form>
</template>

<style scoped>
.bounds {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.pair {
  max-height: 9em;
  overflow: auto;
}
</style>
