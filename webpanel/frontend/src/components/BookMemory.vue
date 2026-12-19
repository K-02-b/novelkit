<script setup>
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { Plus, Sparkles, ArrowLeft, LoaderCircle, RefreshCw } from '@lucide/vue'
import { request, post, workPath, usePreference } from '../api'
import { chapterTitle } from '../book'
import { restoreStoryAnchor, storyAnchor } from '../storyVisit'

const props = defineProps({
  work: String,
  chapter: Object,
  selected: { type: Array, default: () => [] },
  term: String,
  memoryEnabled: Boolean,
  restore: Object,
})
const emit = defineEmits(['saved', 'top', 'jump'])
const path = workPath(props.work, '/memory')
const endpoint = props.chapter ? path + '/' + props.chapter.num : path
const saved = props.restore?.view === 'cards' ? props.restore : null
const panel = ref(null)
const record = shallowRef(null)
const busy = ref('')
const error = ref('')
const success = ref('')
const query = ref(saved?.query ?? '')
const limit = ref(saved?.limit ?? 12)
const kind = usePreference('memory.collection', 'cards', {
  scope: () => props.work,
  choices: ['cards', 'examples'],
})
if (saved) kind.value = saved.kind
const filter = ref(saved?.filter ?? 'all')
const form = ref(null)
const original = shallowRef(null)
const sourcePage = shallowRef(null)
const sourceNumber = ref('')
const exampleNumber = ref('')
const examplePage = shallowRef(null)
const row = ref(1)
const suggestedCard = ref(false)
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
        [
          i.name,
          ...(i.aliases || []),
          i.facts,
          i.voice,
          i.chapter,
          i.zh,
          i.en,
          i.source?.quote,
          i.source?.chapter,
        ]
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

function jump(item) {
  const point = item.source
    ? { number: item.source.chapter, paragraph: item.source.paragraph }
    : { number: item.chapter, row: item.row }
  if (!props.chapter) {
    point.storyState = {
      view: 'cards',
      kind: kind.value,
      filter: filter.value,
      query: query.value,
      limit: limit.value,
      anchor: storyAnchor(panel.value, item.id),
    }
  }
  emit('jump', point)
}

function edit(item = {}, fromNow = false, suggested = false) {
  clear()
  original.value = fromNow ? null : item
  sourcePage.value = null
  sourceNumber.value = ''
  suggestedCard.value = suggested
  form.value = {
    id: fromNow ? undefined : item.id,
    kind: item.kind || 'character',
    name: item.name || '',
    chapter: (!fromNow ? item.chapter : undefined) ?? props.chapter?.num ?? '',
    aliases: (item.aliases || []).join('、'),
    pronouns: item.pronouns || '',
    facts: item.facts || '',
    voice: item.voice || '',
    source: original.value?.source || null,
  }
  initial = JSON.stringify(form.value)
  emit('top')
  nextTick(() => first.value?.focus({ preventScroll: true }))
}
const sourceAt = computed(() => (sourceNumber.value === '' ? form.value?.chapter : sourceNumber.value))
function validNumber(n) {
  return Number.isInteger(n) && n >= 0 && n <= 999999999
}
async function loadSource(number, link) {
  if (busy.value) return
  clear()
  busy.value = 'source'
  const editing = form.value
  try {
    const page = await request(workPath(props.work, '/chapter/' + number))
    if (disposed || editing !== form.value) return
    if (!page.zh_paragraphs) throw new Error('找不到出处章节的原文')
    sourcePage.value = page
    const selected =
      number === props.chapter?.num && page.version === props.chapter.version
        ? [...props.selected]
            .sort((a, b) => a - b)
            .map((i) => page.rows[i - 1]?.zh)
            .join('\n')
        : ''
    const previous = link?.chapter === number ? link.quote : ''
    form.value.source = { chapter: number, quote: previous || (selected.length <= 360 ? selected : '') }
  } catch (e) {
    error.value = e.message
    emit('top')
  } finally {
    busy.value = ''
  }
}
function detach() {
  if (
    original.value?.source &&
    !confirm('解除关联后，此卡将由你独立维护，原文变动不会自动停用。确定解除关联？')
  )
    return
  sourcePage.value = null
  form.value.source = null
}
const paragraphs = computed(() => sourcePage.value?.rows.flatMap((row) => row.zh_parts) || [])
const excerpt = computed(() => {
  const quote = form.value?.source?.quote
  if (!quote || !sourcePage.value) return ''
  const zh = paragraphs.value.join('\n')
  const start = zh.indexOf(quote)
  if (start < 0 || zh.indexOf(quote, start + 1) >= 0) return ''
  const first = zh.slice(0, start).split('\n').length - 1
  return paragraphs.value.slice(first, first + quote.split('\n').length).join('\n')
})
const passages = computed(() => {
  if (!form.value || !sourcePage.value) return []
  const names = [form.value.name, ...form.value.aliases.split(/[、,，\n]/)]
    .map((s) => s.trim())
    .filter(Boolean)
  return paragraphs.value
    .map((zh, i) => ({ zh, paragraph: i + 1 }))
    .filter(({ zh }) => names.some((n) => zh.includes(n)))
})
function pickQuote(event) {
  form.value.source.quote = event.target.value
  event.target.value = ''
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
  examplePage.value = null
  try {
    record.value = await request(endpoint)
    if (filter.value === 'stale' && !record.value[kind.value].some((i) => i.stale)) filter.value = 'all'
    if (open && saved) nextTick(() => restoreStoryAnchor(panel.value, saved.anchor))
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
    if (change.action === 'remember') {
      choose('examples')
    } else if (change.card) {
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
    { action: 'save', card, id, rebind: !!sourcePage.value, chapter_version: sourcePage.value?.version },
    '已保存「' + card.name + '」，从' + chapterTitle(card.chapter) + '开始生效',
  )
}
function drop(item) {
  const card = kind.value === 'cards'
  if (
    !confirm(
      card
        ? '删除「' + item.name + '」' + chapterTitle(item.chapter) + '的记录？如有更早版本，会恢复使用。'
        : '移除这条译例？章节原文和译文会保留。',
    )
  )
    return
  write({ action: card ? 'delete' : 'forget', id: item.id }, card ? '已删除该版本' : '已移除译例')
}

// Approved examples always point at an actual aligned row. Never accept a
// freehand replacement here or rebind changed text without showing it first.
const pair = computed(() => examplePage.value?.rows[row.value - 1])
watch([exampleNumber, kind], () => {
  examplePage.value = null
})
async function loadExamples() {
  if (busy.value || !validNumber(exampleNumber.value)) return
  clear()
  examplePage.value = null
  busy.value = 'examples'
  try {
    const page = await request(workPath(props.work, '/chapter/' + exampleNumber.value))
    if (disposed || page.num !== exampleNumber.value || kind.value !== 'examples') return
    if (!page.zh_paragraphs || !page.en_paragraphs)
      throw new Error('该章缺少中英对照，请先补齐原文和译文。')
    examplePage.value = page
    row.value = 1
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = ''
  }
}
function remember() {
  const page = examplePage.value
  if (!page || !pair.value?.zh || !pair.value.en || busy.value) return
  const existing = record.value.examples.some((i) => i.chapter === page.num && i.row === row.value)
  if (
    !confirm(
      `确认${chapterTitle(page.num)}第 ${row.value} 行已校对，${existing ? '替换原译例' : '存为译例'}？后续章节会按需向翻译模型提供这组中英对照。`,
    )
  )
    return
  write(
    {
      action: 'remember',
      chapter: page.num,
      chapter_version: page.version,
      rows: [row.value],
    },
    '已保存译例',
  )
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
  <div ref="panel" class="stack">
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
      <p class="info" v-if="suggestedCard">模型草稿，请核对原文和代词指向</p>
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
            placeholder="输入章号，0 表示简介"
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
      <div class="entry stack">
        <div class="row between wrap">
          <strong
            >原文依据{{ form.source ? ' · ' + chapterTitle(form.source.chapter) : '（可选）' }}</strong
          >
          <button
            v-if="form.source"
            type="button"
            class="ghost small"
            :disabled="!!busy"
            @click="detach"
          >
            解除关联
          </button>
        </div>
        <template v-if="sourcePage">
          <label v-if="passages.length"
            >选取含名称或别名的段落
            <select @change="pickQuote">
              <option value="">选择后填入引句</option>
              <option v-for="p in passages" :key="p.paragraph" :value="p.zh.slice(0, 360)">
                第 {{ p.paragraph }} 段 · {{ p.zh.slice(0, 54) }}
              </option>
            </select>
          </label>
          <label
            >原文连续引句
            <textarea
              v-model.trim="form.source.quote"
              rows="3"
              maxlength="360"
              required
              placeholder="摘录一处含名称或别名的原文，须在该章唯一，最多 360 字"
            />
          </label>
          <p v-if="excerpt" class="pair">当前原文 · {{ excerpt }}</p>
          <p v-else-if="form.source.quote" class="warn">未找到唯一匹配，请重新选择或补充引句。</p>
          <p class="tip">请对照引句核实卡片信息。保存后，所引段落移动或改写时将自动停用此版本。</p>
        </template>
        <template v-else-if="form.source">
          <p class="pair">第 {{ form.source.paragraph }} 段起 · {{ form.source.quote }}</p>
          <p v-if="original.stale" class="warn">
            原文依据失效，此版本已停用。请核实最新原文并重新关联。
          </p>
          <p v-else class="tip">所引段落移动或改写后，此版本将自动停用。</p>
        </template>
        <p v-else class="tip">手工卡片可独立维护。关联原文后，所引段落移动或改写时将自动停用此版本。</p>
        <div class="row wrap tight">
          <button
            v-if="original?.source"
            type="button"
            class="small"
            :disabled="!!busy"
            @click="loadSource(original.source.chapter, original.source)"
          >
            重新关联原文
          </button>
          <button
            v-if="chapter?.has_origin && original?.source?.chapter !== chapter.num"
            type="button"
            class="small"
            :disabled="!!busy"
            @click="loadSource(chapter.num)"
          >
            关联本章原文
          </button>
          <template v-if="!chapter && !form.source">
            <label class="flex"
              >出处章号
              <input
                v-model.number="sourceNumber"
                :disabled="!!busy"
                type="number"
                min="0"
                max="999999999"
                placeholder="留空使用生效章"
              />
            </label>
            <button
              type="button"
              class="small"
              :disabled="!!busy || !validNumber(sourceAt)"
              @click="loadSource(sourceAt)"
            >
              关联原文
            </button>
          </template>
        </div>
      </div>
      <p class="tip">
        同名卡按章节使用最近生效的完整版本。后文揭露的身份请从揭露那章另存。英文译名在「指定术语」中管理。
      </p>
      <div class="row wrap between">
        <button type="button" class="ghost" @click="back">取消</button>
        <button
          type="submit"
          class="primary"
          :disabled="!!busy || !!(form.source && original?.stale && !sourcePage)"
        >
          保存记忆卡
        </button>
      </div>
    </form>
    <template v-else-if="record">
      <div class="stack tight">
        <div v-if="chapter" class="row wrap between">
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
            只看本章匹配的
          </button>
        </div>
        <div class="row tight wrap">
          <button :aria-pressed="kind === 'cards'" class="small" @click="choose('cards')">
            人物与设定 {{ record.cards.length }}
          </button>
          <button :aria-pressed="kind === 'examples'" class="small" @click="choose('examples')">
            已校译例 {{ record.examples.length }}
          </button>
          <button
            v-if="!chapter"
            class="icon ghost"
            style="margin-left: auto"
            :disabled="!!busy"
            aria-label="刷新本书记忆"
            @click="reload()"
          >
            <RefreshCw :class="{ spin: busy === 'reading' }" />
          </button>
        </div>
        <p v-if="!memoryEnabled" class="warn">
          已在翻译选项中暂停使用本书记忆。仍可在这里维护，翻译时不会附带卡片和译例。
        </p>
        <p v-else class="tip">
          本书翻译和审校时，会把命中的卡片、已校中英译例发给当前模型。卡片按章生效，译例只来自前文。
        </p>
        <div v-if="chapter || kind === 'cards'" class="row wrap tight">
          <button class="primary" :disabled="!!busy" @click="edit()"><Plus />新建记忆卡</button>
          <button v-if="chapter?.has_origin" :disabled="!!busy" @click="suggest">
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
            ><button class="small" @click="edit(draft.card, false, true)">核对并编辑</button>
          </div>
          <p>{{ draft.card.facts }} {{ draft.card.voice }}</p>
          <p class="tip">原文 · {{ draft.evidence }}</p>
        </div>
      </div>
      <div class="stack tight">
        <input
          v-if="record[kind].length"
          type="search"
          v-model="query"
          aria-label="搜索本书记忆"
          placeholder="搜索名称、原句或章节"
        />
        <p class="tip" v-if="kind === 'examples'">
          批量添加可在中英对照页勾选行号，再点「存为译例」。原文或译文改动后，需重新校对并保存。
        </p>
        <details v-if="!chapter && kind === 'examples'" class="entry">
          <summary>从中英对照添加或更新译例</summary>
          <div class="stack tight">
            <form class="row tight wrap" @submit.prevent="loadExamples">
              <label class="flex"
                >译例章号
                <input
                  v-model.number="exampleNumber"
                  :disabled="!!busy"
                  type="number"
                  required
                  min="0"
                  max="999999999"
                  placeholder="输入章号，0 表示简介"
                />
              </label>
              <button class="small" :disabled="!!busy || !validNumber(exampleNumber)">读取对照</button>
            </form>
            <template v-if="examplePage">
              <label
                >选择对照行
                <select v-model.number="row">
                  <option v-for="(entry, i) in examplePage.rows" :key="i" :value="i + 1">
                    第 {{ i + 1 }} 行 · {{ entry.zh?.slice(0, 32) || '缺原文' }}
                  </option>
                </select>
              </label>
              <div v-if="pair?.zh && pair.en" class="pair stack tight">
                <p>{{ pair.zh }}</p>
                <p class="en">{{ pair.en }}</p>
              </div>
              <p v-else class="warn">该行缺少中英对照，请换一行或先到对照页补齐。</p>
              <button
                class="primary small"
                :disabled="!!busy || !pair?.zh || !pair.en"
                @click="remember"
              >
                存为译例
              </button>
            </template>
          </div>
        </details>
        <button
          v-if="record[kind].some((i) => i.stale)"
          class="small"
          :aria-pressed="filter === 'stale'"
          @click="filter = filter === 'stale' ? 'all' : 'stale'"
        >
          {{ kind === 'cards' ? '只看失效卡片' : '只看失效译例' }}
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
        <article
          class="stack entry"
          v-for="item in items.slice(0, limit)"
          :key="item.id"
          :data-story-id="item.id"
        >
          <div class="row wrap between tight">
            <strong v-if="kind === 'cards'"
              >{{ item.name }} {{ item.pronouns }}
              <small
                >{{ item.kind === 'character' ? '人物' : '设定' }} ·
                {{ chapterTitle(item.chapter) }}起</small
              ></strong
            >
            <strong v-else>{{ chapterTitle(item.chapter) }} · 第 {{ item.row }} 行</strong>
            <small class="accent" v-if="selectedIds.has(item.id)">{{
              memoryEnabled ? '本章匹配' : '本章匹配 · 已暂停'
            }}</small>
            <small class="warn" v-else-if="item.stale"
              >{{ kind === 'cards' ? '原文依据失效' : '原文或译文变化' }} · 已停用</small
            >
            <small v-else-if="chapter && item.chapter > chapter.num">后文</small>
          </div>
          <template v-if="kind === 'cards'">
            <p class="tip" v-if="item.aliases.length">别名 · {{ item.aliases.join('、') }}</p>
            <p v-if="item.facts">{{ item.facts }}</p>
            <p v-if="item.voice" class="pair">口吻 · {{ item.voice }}</p>
            <div v-if="item.source" class="pair stack tight">
              <p>{{ item.source.quote }}</p>
              <div>
                <button class="inline" @click="jump(item)">
                  {{ chapterTitle(item.source.chapter) }} · 原文第 {{ item.source.paragraph }} 段
                </button>
              </div>
            </div>
            <div class="row tight wrap">
              <button class="small" :disabled="!!busy" @click="edit(item)">编辑此版本</button>
              <button
                v-if="(!chapter || item.chapter < chapter.num) && !item.stale"
                class="small"
                :disabled="!!busy"
                @click="edit(item, true)"
              >
                {{ chapter ? '从本章另存' : '另存版本' }}
              </button>
              <button class="ghost danger small" :disabled="!!busy" @click="drop(item)">删除</button>
            </div>
          </template>
          <template v-else>
            <p>{{ item.zh }}</p>
            <p class="en" v-if="!item.stale">{{ item.en }}</p>
            <div class="row tight">
              <button class="small" @click="jump(item)">查看原章</button>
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
