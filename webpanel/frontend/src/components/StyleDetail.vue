<script setup>
import { ref, computed, watch } from 'vue'
import { Pin, Sparkles, Save, Trash2, LoaderCircle, Search, ChevronDown, RefreshCw } from '@lucide/vue'
import { request, post, remove, notify, report, useLoader } from '../api'
import { sourceName, splitTags, chapterLabel } from '../styleRefs'
import StyleTags from './StyleTags.vue'
import LoadingState from './LoadingState.vue'
const props = defineProps({ id: String, tags: Array })
const emit = defineEmits(['dirty', 'busy', 'update', 'dropped', 'use'])
const path = '/api/styles/' + props.id
const { load, error, busy } = useLoader()
const reader = useLoader()
const book = ref()
const title = ref('')
const category = ref('')
const guide = ref('')
const status = ref('')
const trouble = ref('')
const draft = ref(null)
const search = ref('')
const selected = ref(new Set())
const open = ref(null)
const preview = ref(null)
const matches = computed(() =>
  book.value.chapters.filter((c) =>
    (c.title + ' ' + c.scene + ' ' + c.num).toLowerCase().includes(search.value.toLowerCase().trim()),
  ),
)
const dirty = computed(
  () =>
    !!book.value &&
    (guide.value !== book.value.guide ||
      title.value !== book.value.title ||
      JSON.stringify(splitTags(category.value)) !== JSON.stringify(book.value.tags)),
)
watch(dirty, (v) => emit('dirty', v || !!draft.value), { flush: 'sync' })
watch(draft, (v) => emit('dirty', !!v || dirty.value), { flush: 'sync' })
watch(status, (v) => emit('busy', !!v), { flush: 'sync' })
function setBook(data) {
  book.value = data
  title.value = data.title
  guide.value = data.guide
  category.value = data.tags.join('，')
  draft.value = null
  trouble.value = ''
}
function refresh() {
  if (dirty.value && !confirm('放弃未保存的文风说明和分类更改吗？')) return
  load(
    (signal) => request(path, { signal }),
    (data) => setBook(data.book),
  )
}
refresh()
async function save() {
  if (status.value) return
  status.value = 'save'
  trouble.value = ''
  try {
    const res = await post(path, {
      version: book.value.version,
      guide: guide.value,
      title: title.value,
      tags: splitTags(category.value),
    })
    setBook(res.book)
    emit('update', res.book)
    notify('已保存文风说明与分类')
  } catch (e) {
    trouble.value = e.message
  } finally {
    status.value = ''
  }
}
async function discard() {
  if (
    status.value ||
    !confirm('将《' + book.value.title + '》移到参考库回收站？已固定的章节将不再使用，原作品不会改变。')
  )
    return
  status.value = 'delete'
  try {
    await remove(path, { version: book.value.version })
    emit('dropped')
  } catch (e) {
    report(e)
  } finally {
    status.value = ''
  }
}
async function summarize() {
  if (status.value) return
  const scope = selected.value.size ? '已选的 ' + selected.value.size + ' 章' : '全书'
  if (
    !confirm(
      '从' +
        scope +
        '中抽样，向当前配置的模型发送最多 8 章、合计 12,000 个正文字符，可能产生费用。确认有权使用这些内容，并生成文风草稿吗？',
    )
  )
    return
  status.value = 'ai'
  trouble.value = ''
  try {
    draft.value = await post(path + '/summarize', {
      version: book.value.version,
      numbers: [...selected.value],
      consent: true,
    })
  } catch (e) {
    trouble.value = e.message
  } finally {
    status.value = ''
  }
}
function useDraft() {
  guide.value = draft.value.guide
  category.value = splitTags([category.value, ...draft.value.tags].join('，'))
    .slice(0, 12)
    .join('，')
  draft.value = null
}
function show(n) {
  open.value = open.value === n ? null : n
  preview.value = null
  if (open.value != null)
    reader.load(
      (signal) => request(path + '/chapters/' + n, { signal }),
      (r) => {
        preview.value = r
      },
    )
}
function use() {
  emit(
    'use',
    [...selected.value].map((num) => ({ book: props.id, num })),
  )
}
</script>
<template>
  <LoadingState v-if="busy || error || !book" :error="error" @retry="refresh" />
  <section v-else class="card section stack style-detail">
    <div class="row between wrap">
      <div class="row wrap tight">
        <span class="badge positive">{{ sourceName(book.kind) }}</span>
        <small>{{ book.chapters.length }} 章 · {{ book.words.toLocaleString() }} 词</small>
      </div>
      <button class="danger ghost small" :disabled="!!status" @click="discard"><Trash2 />移除</button>
    </div>
    <fieldset class="stack" :disabled="!!status">
      <label>参考书名<input v-model="title" maxlength="120" /></label>
      <StyleTags v-model="category" :tags="tags" label="参考书分类" />
      <div class="stack tight">
        <div class="row between wrap tight">
          <h2>样本章节</h2>
          <small
            >已选 {{ selected.size }} 章
            <button v-if="selected.size" class="small ghost" @click="selected = new Set()">
              清空
            </button></small
          >
        </div>
        <label v-if="book.chapters.length > 6" class="search"
          ><Search /><input
            type="search"
            v-model="search"
            placeholder="按标题、章号或场景筛选"
            aria-label="筛选参考章节"
        /></label>
        <div class="style-list">
          <div class="style-row" v-for="c in matches" :key="c.num">
            <div class="row tight">
              <input type="checkbox" :aria-label="'选取 ' + c.title" :value="c.num" v-model="selected" />
              <button
                class="ghost flex chapter-sample"
                :aria-expanded="open === c.num"
                @click="show(c.num)"
              >
                <span class="flex">{{ c.title }}</span><small>{{ c.scene }}</small>
                <ChevronDown :class="{ flip: open === c.num }" />
              </button>
            </div>
            <div v-if="open === c.num" class="stack tight style-sample">
              <p class="quiet">
                {{ c.words.toLocaleString() }} 词 · 段落中位数 {{ c.median }} 词 · 引号开头段落
                {{ c.dialogue }}%
              </p>
              <p class="alert" v-if="reader.error.value">{{ reader.error.value }}</p>
              <p class="style-quote" lang="en" v-else-if="preview">
                {{ preview.text }}{{ preview.truncated ? '…' : '' }}
              </p>
              <small v-else>正在读取…</small>
            </div>
          </div>
          <p v-if="!matches.length" class="quiet">没有匹配的章节</p>
        </div>
        <div class="row wrap tight">
          <button :disabled="!!draft" @click="summarize">
            <LoaderCircle class="spin" v-if="status === 'ai'" /><Sparkles v-else />
            {{ status === 'ai' ? '正在分析…' : selected.size ? 'AI 总结选中章节' : 'AI 总结全书' }}
          </button>
          <button :disabled="!selected.size || selected.size > 4 || dirty || !!draft" @click="use">
            <Pin />固定到作品
          </button>
        </div>
        <p class="quiet">
          AI 最多抽取 8 章，生成可编辑的文风草稿。{{
            selected.size > 4
              ? '固定参考最多选 4 章。'
              : dirty
                ? '先保存修改，再固定到作品。'
                : '勾选 1 到 4 章可固定到指定作品。'
          }}
        </p>
      </div>
      <div v-if="draft" class="style-draft stack">
        <div class="row wrap between tight">
          <strong>AI 文风草稿</strong
          ><small>已抽取 {{ draft.sampled.length }} 章 · {{ draft.chars.toLocaleString() }} 字符</small>
        </div>
        <small
          >{{ draft.model
          }}<template v-if="draft.usage?.total_tokens">
            · {{ draft.usage.total_tokens.toLocaleString() }} tokens</template
          ></small
        >
        <small>取样自 {{ draft.sampled.map((n) => chapterLabel(book, n)).join('、') }}</small>
        <div v-if="draft.observations" class="stack tight">
          <strong>样本观察</strong>
          <p>{{ draft.observations }}</p>
          <small>供你核对样本，填入说明时会略过这部分。</small>
        </div>
        <p v-for="warning in draft.warnings" :key="warning" role="alert" class="alert">{{ warning }}</p>
        <details v-if="draft.signals">
          <summary>查看叙述人称和时态线索</summary>
          <p class="quiet" v-if="draft.signals.paragraphs">
            跳过带双引号等对白标记的段落后，抽样中剩
            {{ draft.signals.paragraphs }} 段。代词出现次数为 I / we {{ draft.signals.i_we }} 次，you
            {{ draft.signals.you }} 次，he / she / they
            {{ draft.signals.he_she_they }} 次。常见助动词现在式 {{ draft.signals.present }} 次，过去式
            {{ draft.signals.past }} 次。请结合原文判断。
          </p>
          <p v-else class="quiet">抽样中缺少可识别的叙述段，请检查草稿中的人称和时态判断。</p>
        </details>
        <strong>翻译建议</strong>
        <p>{{ draft.guide }}</p>
        <p v-if="draft.tags.length" class="quiet">建议分类 · {{ draft.tags.join(' / ') }}</p>
        <div class="row wrap tight">
          <button @click="useDraft">填入说明并合并分类</button
          ><button class="ghost" @click="draft = null">舍弃草稿</button>
        </div>
      </div>
      <label
        >文风说明
        <textarea
          rows="6"
          v-model="guide"
          maxlength="800"
          placeholder="可以直接填写，也可以先生成 AI 草稿。记录对白、动作、内心活动和叙事的写法，避免写入具体角色或情节。"
        />
        <small>保存后随匹配的章节一起使用 · {{ guide.length }} / 800</small>
      </label>
    </fieldset>
    <div v-if="trouble" class="alert" role="alert">
      {{ trouble }}
      <RouterLink to="/settings" v-if="trouble.includes('API Key')" class="text-link"
        >打开设置</RouterLink
      >
      <button class="small" @click="refresh" v-else-if="trouble.includes('刷新')">
        <RefreshCw />刷新参考书
      </button>
    </div>
    <div class="row between wrap tight">
      <small>{{ draft ? '请先处理 AI 草稿' : dirty ? '有未保存的修改' : '已与参考库同步' }}</small>
      <button class="primary" :disabled="!dirty || !title.trim() || !!status || !!draft" @click="save">
        <Save />保存参考书
      </button>
    </div>
  </section>
</template>
