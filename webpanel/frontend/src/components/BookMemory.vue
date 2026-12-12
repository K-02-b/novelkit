<script setup>
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { Plus, Sparkles, ArrowLeft, LoaderCircle } from '@lucide/vue'
import { request, post, workPath } from '../api'

const props = defineProps({
  work: String,
  chapter: Object,
  selected: Array,
  term: String,
  memoryEnabled: Boolean,
})
const emit = defineEmits(['saved', 'top', 'jump'])
const path = workPath(props.work, '/memory')
const endpoint = path + '/' + props.chapter.num
const record = shallowRef(null)
const busy = ref('')
const error = ref('')
const success = ref('')
const query = ref('')
const limit = ref(12)
const kind = ref('cards')
const filter = ref('all')
const form = ref(null)
const evidence = ref('')
const drafts = ref(null)
const first = ref(null)
let initial = ''
let disposed = false
onBeforeUnmount(() => {
  disposed = true
})
const selectedIds = computed(() => new Set(record.value?.selected[kind.value].map((i) => i.id)))
const items = computed(() => {
  if (!record.value) return []
  const search = query.value.toLowerCase().trim()
  return record.value[kind.value]
    .filter((i) => {
      if (filter.value === 'current' && !selectedIds.value.has(i.id)) return false
      if (filter.value === 'stale' && !i.stale) return false
      return (
        !search ||
        [i.name, ...(i.aliases || []), i.facts, i.voice, i.chapter, i.zh, i.en]
          .join(' ')
          .toLowerCase()
          .includes(search)
      )
    })
    .sort(
      (a, b) =>
        Number(selectedIds.value.has(b.id)) - Number(selectedIds.value.has(a.id)) ||
        b.chapter - a.chapter,
    )
})
watch([query, kind, filter], () => {
  limit.value = 12
})
function clear() {
  error.value = ''
  success.value = ''
}
function canLeave() {
  if (busy.value === 'writing') return false
  return !form.value || initial === JSON.stringify(form.value) || confirm('放弃尚未保存的记忆卡修改？')
}
defineExpose({ canLeave })

function edit(item = {}, fromNow = false, quote = '') {
  clear()
  form.value = {
    id: fromNow ? undefined : item.id,
    kind: item.kind || 'character',
    name: item.name || '',
    chapter: fromNow ? props.chapter.num : (item.chapter ?? props.chapter.num),
    aliases: (item.aliases || []).join('、'),
    pronouns: item.pronouns || '',
    facts: item.facts || '',
    voice: item.voice || '',
  }
  evidence.value = quote
  initial = JSON.stringify(form.value)
  emit('top')
  nextTick(() => first.value?.focus({ preventScroll: true }))
}
function back() {
  if (!canLeave()) return
  form.value = null
  clear()
  emit('top')
}
function choose(next) {
  kind.value = next
  filter.value = 'all'
  query.value = ''
}
async function reload(open = false) {
  busy.value = 'reading'
  error.value = ''
  try {
    record.value = await request(endpoint)
    if (open && props.term) edit({ name: props.term })
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = ''
  }
}
reload(true)
async function write(change, message) {
  if (busy.value) return
  clear()
  busy.value = 'writing'
  try {
    await post(path, { ...change, version: record.value.version })
    if (disposed) return
    form.value = null
    if (change.card) {
      if (drafts.value) drafts.value = drafts.value.filter((d) => d.card.name !== change.card.name)
      choose('cards')
    }
    success.value = message
    emit('saved', false)
    emit('top')
    await reload()
  } catch (e) {
    error.value = e.message
    emit('top')
  } finally {
    busy.value = ''
  }
}
function save() {
  const { id, aliases, ...card } = form.value
  card.aliases = aliases
    .split(/[、,，\n]/)
    .map((s) => s.trim())
    .filter(Boolean)
  write(
    { action: 'save', card, id },
    '已保存「' + card.name + '」，从第 ' + card.chapter + ' 章开始生效',
  )
}
function drop(item) {
  const card = kind.value === 'cards'
  if (
    !confirm(
      card
        ? '删除「' + item.name + '」第 ' + item.chapter + ' 章的记录？如有更早版本，会恢复使用。'
        : '移除这条译例？章节原文和译文会保留。',
    )
  )
    return
  write({ action: card ? 'delete' : 'forget', id: item.id }, card ? '已删除该版本' : '已移除译例')
}
async function suggest() {
  const source = props.selected.length ? '选中的 ' + props.selected.length + ' 行' : '本章'
  if (
    !confirm(
      '将' +
        source +
        '的中文原文（最多前 6000 字）发送给当前模型，可能产生费用。每张草稿需由你核对保存，继续吗？',
    )
  )
    return
  clear()
  busy.value = 'suggesting'
  drafts.value = null
  try {
    const data = await post(endpoint + '/suggest', {
      chapter_version: props.chapter.version,
      rows: props.selected,
      consent: true,
    })
    drafts.value = data.drafts
    emit('top')
  } catch (e) {
    error.value = e.message
    emit('top')
  } finally {
    busy.value = ''
  }
}
</script>
<template>
  <div class="stack">
    <p v-if="error" class="alert" role="alert">
      {{ error }}
      <button v-if="!form" class="small" @click="reload()">重新加载</button>
    </p>
    <p v-if="success" role="status" class="info">{{ success }}</p>
    <p v-if="busy === 'reading' && !record" role="status">正在读取本书记忆…</p>
    <form v-if="form" class="stack" @submit.prevent="save">
      <div class="row tight wrap between">
        <button type="button" class="small ghost" @click="back"><ArrowLeft />返回列表</button>
        <strong>{{ form.id ? '编辑记忆卡' : '新建记忆卡' }}</strong>
      </div>
      <div class="info stack tight" v-if="evidence">
        <strong>模型草稿，请核对原文和代词指向</strong>
        <p>{{ evidence }}</p>
      </div>
      <div class="fields">
        <label
          >中文名称<input
            ref="first"
            v-model.trim="form.name"
            required
            maxlength="32"
            placeholder="如 九爷"
        /></label>
        <label
          >类别<select v-model="form.kind">
            <option value="character">人物</option>
            <option value="setting">设定</option>
          </select></label
        >
      </div>
      <label
        >别名或其他称呼<input
          v-model="form.aliases"
          placeholder="用顿号分隔，仅填写确指同一人的称呼"
          maxlength="340"
      /></label>
      <div class="fields">
        <label
          >从第几章生效<input
            v-model.number="form.chapter"
            required
            type="number"
            min="0"
            max="999999999"
        /></label>
        <label v-if="form.kind === 'character'"
          >英文代词<select v-model="form.pronouns">
            <option value="">按原文判断</option>
            <option v-for="p in ['she/her', 'he/him', 'they/them', 'it/its']" :key="p">{{ p }}</option>
          </select></label
        >
      </div>
      <label
        >{{ form.kind === 'character' ? '身份与关系' : '设定与限制' }}
        <textarea
          v-model.trim="form.facts"
          maxlength="360"
          rows="3"
          :placeholder="
            form.kind === 'character'
              ? '如 船主的女儿，船员都称她九爷。'
              : '写下已确定的规则、地点或物件特征。'
          "
        />
      </label>
      <label v-if="form.kind === 'character'"
        >怎么说话
        <textarea
          v-model.trim="form.voice"
          maxlength="240"
          rows="3"
          placeholder="如 对孩子轻声安抚，面对挑衅时只说短句。"
        />
      </label>
      <p class="tip">
        同名卡按章节使用最近生效的完整版本。后文揭露的身份请从揭露那章另存。英文译名在「指定术语」中管理。
      </p>
      <div class="row wrap between">
        <button type="button" class="ghost" @click="back">取消</button>
        <button type="submit" class="primary" :disabled="!!busy">保存记忆卡</button>
      </div>
    </form>
    <template v-else-if="record">
      <div class="stack tight">
        <div class="row wrap between">
          <strong
            >本章匹配 {{ record.selected.cards.length }} 张卡片 ·
            {{ record.selected.examples.length }} 条译例</strong
          >
          <button
            v-if="record[kind].length"
            class="small ghost"
            :aria-pressed="filter === 'current'"
            @click="filter = filter === 'current' ? 'all' : 'current'"
          >
            只看本章用到的
          </button>
        </div>
        <p v-if="!memoryEnabled" class="warn">
          已在翻译选项中暂停使用本书记忆。仍可在这里维护，翻译时不会附带卡片和译例。
        </p>
        <p v-else class="tip">
          本书翻译和审校时，会把命中的卡片、已校中英译例发给当前模型。卡片按章生效，译例只来自前文。
        </p>
        <div class="row wrap tight">
          <button class="primary" :disabled="!!busy" @click="edit()"><Plus />新建记忆卡</button>
          <button v-if="chapter.has_origin" :disabled="!!busy" @click="suggest">
            <LoaderCircle v-if="busy === 'suggesting'" class="spin" /><Sparkles v-else />
            {{
              busy === 'suggesting'
                ? '模型提取中…'
                : selected.length
                  ? '从选段提取草稿'
                  : '从本章提取草稿'
            }}
          </button>
        </div>
      </div>
      <div class="stack tight" v-if="drafts">
        <div class="row between">
          <strong>{{ drafts.length ? '待核对的模型草稿' : '暂无可核对的草稿' }}</strong><button
            class="ghost small"
            @click="drafts = null"
          >
            收起草稿
          </button>
        </div>
        <div class="entry stack" v-for="(draft, i) in drafts" :key="i">
          <div class="row between">
            <strong>{{ draft.card.name }} {{ draft.card.pronouns }}</strong
            ><button class="small" @click="edit(draft.card, false, draft.evidence)">核对并编辑</button>
          </div>
          <p>{{ draft.card.facts }} {{ draft.card.voice }}</p>
          <p class="tip">原文 · {{ draft.evidence }}</p>
        </div>
      </div>
      <div class="stack tight">
        <div class="row tight wrap">
          <button :aria-pressed="kind === 'cards'" class="small" @click="choose('cards')">
            人物与设定 {{ record.cards.length }}
          </button>
          <button :aria-pressed="kind === 'examples'" class="small" @click="choose('examples')">
            已校译例 {{ record.examples.length }}
          </button>
          <input
            v-if="record[kind].length"
            class="flex"
            type="search"
            v-model="query"
            aria-label="搜索本书记忆"
            placeholder="搜索名称、原句或章节"
          />
        </div>
        <p class="tip" v-if="kind === 'examples'">
          在对照页勾选行号，再点「存为译例」。修改原文或译文后，请重新校对并保存。
        </p>
        <button
          v-if="kind === 'examples' && record.examples.some((i) => i.stale)"
          class="small"
          :aria-pressed="filter === 'stale'"
          @click="filter = filter === 'stale' ? 'all' : 'stale'"
        >
          只看失效译例
        </button>
        <p v-if="!items.length" class="pair muted">
          {{
            record[kind].length
              ? '没有符合条件的记录'
              : kind === 'cards'
                ? '还没有记忆卡。选中原文中的人名，也可以直接建卡。'
                : '还没有保存译例。'
          }}
        </p>
        <article class="stack entry" v-for="item in items.slice(0, limit)" :key="item.id">
          <div class="row wrap between tight">
            <strong v-if="kind === 'cards'"
              >{{ item.name }} {{ item.pronouns }}
              <small
                >{{ item.kind === 'character' ? '人物' : '设定' }} · 第 {{ item.chapter }} 章起</small
              ></strong
            >
            <strong v-else>第 {{ item.chapter }} 章 · 第 {{ item.row }} 行</strong>
            <small class="accent" v-if="selectedIds.has(item.id)">本章用到</small>
            <small class="warn" v-else-if="item.stale">原文或译文变化 · 已停用</small>
            <small v-else-if="item.chapter > chapter.num">后文</small>
          </div>
          <template v-if="kind === 'cards'">
            <p class="tip" v-if="item.aliases.length">别名 · {{ item.aliases.join('、') }}</p>
            <p v-if="item.facts">{{ item.facts }}</p>
            <p v-if="item.voice" class="pair">口吻 · {{ item.voice }}</p>
            <div class="row tight wrap">
              <button class="small" :disabled="!!busy" @click="edit(item)">编辑此版本</button>
              <button
                v-if="item.chapter < chapter.num"
                class="small"
                :disabled="!!busy"
                @click="edit(item, true)"
              >
                从本章另存
              </button>
              <button class="ghost danger small" :disabled="!!busy" @click="drop(item)">删除</button>
            </div>
          </template>
          <template v-else>
            <p>{{ item.zh }}</p>
            <p class="en" v-if="!item.stale">{{ item.en }}</p>
            <div class="row tight">
              <button class="small" @click="$emit('jump', { number: item.chapter, row: item.row })">
                查看原章
              </button>
              <button class="ghost danger small" :disabled="!!busy" @click="drop(item)">移除译例</button>
            </div>
          </template>
        </article>
        <button v-if="items.length > limit" @click="limit += 20">
          显示更多 · 还有 {{ items.length - limit }} 条
        </button>
      </div>
    </template>
  </div>
</template>
