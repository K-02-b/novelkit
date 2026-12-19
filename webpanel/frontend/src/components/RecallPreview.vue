<script setup>
import { computed, ref, watch } from 'vue'
import { LoaderCircle } from '@lucide/vue'
import { useLoader, request, workPath, usePreference } from '../api'
import { kindLabels } from '../story'

const props = defineProps({
  work: String,
  chapter: Object,
  selected: Array,
  memoryEnabled: Boolean,
  term: String,
})
defineEmits(['jump', 'create'])
const labels = { past: '只查前文', all: '前后文择优', future: '只查后文' }
const sourceNames = {
  semantic: '本地向量',
  manual: '指定词',
  memory: '人物或设定',
  history: '已知专名',
  cultural: '文化注释',
  contextual: '语境词',
  phrase: '短句线索',
  speaker: '多章对白线索',
  definition: '定义',
  discovered: '自动发现',
}
const preference = usePreference('ragScope', 'all', { choices: Object.keys(labels) })
const enabled = usePreference('rag', true)
const vectors = computed(() => props.chapter.insights?.semantic)
const embed = usePreference('recall.semantic', usePreference('semantic.' + props.work, false).value, {
  scope: () => props.work,
})
const scope = usePreference('recall.scope', props.term ? 'past' : preference.value, {
  scope: () => [props.work, props.term ? 'term' : 'chapter'],
  choices: Object.keys(labels),
})
const entered = ref(props.term || '')
const keyword = ref(entered.value)
const useSelection = ref(!!props.selected.length)
const path = workPath(props.work, '/memory/' + props.chapter.num + '/preview')
const { busy, error, load } = useLoader()
const result = ref(null)
function search(word) {
  entered.value = word.trim()
  keyword.value = entered.value
  preview()
}
const summary = computed(
  () => result.value?.matches.reduce((n, item) => n + item.snippets.length, 0) || 0,
)
function preview() {
  result.value = null
  if (!props.chapter.has_origin) return
  load(
    (signal) =>
      request(path, {
        method: 'POST',
        signal,
        body: {
          chapter_version: props.chapter.version,
          no_memory: !props.memoryEnabled,
          scope: scope.value,
          semantic: !keyword.value && !!(vectors.value?.ready && vectors.value?.indexed && embed.value),
          keyword: keyword.value,
          rows: useSelection.value ? props.selected : [],
        },
      }),
    (data) => {
      result.value = data
    },
  )
}
watch([scope, embed, useSelection, () => props.chapter.version, () => props.memoryEnabled], preview, {
  immediate: true,
})
</script>
<template>
  <div class="stack">
    <div class="stack tight">
      <div class="row wrap between">
        <strong>{{ useSelection ? '选中 ' + selected.length + ' 行' : '本章' }} · 本地检索</strong>
        <select v-model="scope" aria-label="预览检索范围">
          <option v-for="(label, id) in labels" :key="id" :value="id">{{ label }}</option>
        </select>
      </div>
      <form class="row tight" @submit.prevent="search(entered)">
        <input
          class="flex"
          style="min-width: 0"
          v-model="entered"
          type="search"
          maxlength="32"
          aria-label="待查词"
          placeholder="本章中文原词，留空自动检索"
        />
        <button class="small" type="submit" :disabled="!chapter.has_origin || busy">查词</button>
        <button class="small ghost" v-if="keyword" type="button" @click="search('')">恢复自动</button>
      </form>
      <label v-if="!keyword && vectors?.ready && vectors.indexed" class="check"
        ><input v-model="embed" type="checkbox" />预览本地向量检索</label
      >
      <label v-if="selected.length" class="check"
        ><input type="checkbox" v-model="useSelection" />仅预览所选段落</label
      >
      <p class="tip" v-if="keyword">
        只查「{{ keyword }}」和已确认的别名。结果仅供核对，不会改变翻译设置或发送给模型。
      </p>
      <p class="tip" v-else>
        预览不发给模型，不会修改翻译选项。实际任务会按设置使用检索，模型提名、邻段和字数限制可能改变结果。
      </p>
      <p v-if="!memoryEnabled" class="warn">
        已暂停本书记忆，预览不加载卡片、译例、剧情记忆、翻译偏好和规划指令。翻译时仍使用已审定的术语译名。
      </p>
      <p v-if="!enabled" class="warn">已关闭跨章检索。下方的跨章原文仅供查看。</p>
      <p v-else-if="scope !== preference" class="warn">当前翻译选项为「{{ labels[preference] }}」。</p>
    </div>
    <p class="alert" v-if="error">{{ error }} <button class="small" @click="preview">重试</button></p>
    <p v-else-if="busy" role="status" class="row tight">
      <LoaderCircle class="spin" />正在查找相关段落…
    </p>
    <p class="pair" v-else-if="!chapter.has_origin">请先添加中文原文。</p>
    <template v-else-if="result">
      <p class="warn" v-for="warning in result.warnings" :key="warning">{{ warning }}</p>
      <div class="info stack tight">
        <strong
          >{{ result.cards.length }} 张卡片 · {{ result.examples.length }} 条已校译例 ·
          {{ result.facts?.length || 0 }} 条剧情记忆 · {{ summary }} 条检索片段</strong
        >
        <p v-if="result.tones.length">原文语气线索 · {{ result.tones.join('、') }}</p>
        <button
          class="small"
          v-if="
            result.keyword &&
            !result.cards.some((c) => c.name === result.keyword || c.aliases.includes(result.keyword))
          "
          @click="$emit('create', result.keyword)"
        >
          用这个词建记忆卡
        </button>
      </div>
      <section class="stack tight" v-if="result.planning?.length">
        <strong>翻译规划 · {{ result.planning.length }} 条</strong>
        <div v-for="(rule, index) of result.planning" :key="index" class="entry stack">
          <div class="row wrap between tight">
            <strong>{{ rule.entity }}</strong>
            <small>{{ rule.paragraphs }}</small>
          </div>
          <small v-if="rule.scene">适用场景 · {{ rule.scene }}</small>
          <p>{{ rule.instruction }}</p>
        </div>
      </section>
      <div
        v-if="result.cards.length || result.examples.length || result.facts?.length"
        class="stack tight"
        :class="{ 'after-lookup': result.keyword }"
      >
        <strong>本书已确认</strong>
        <div class="entry stack" v-for="fact in result.facts" :key="fact.id">
          <div class="row wrap between tight">
            <strong
              >{{ fact.subject || '本书' }} · {{ kindLabels[fact.kind] }}
              <small>第 {{ fact.revealed }} 章起</small></strong
            >
            <button
              v-if="fact.kind !== 'preference'"
              class="small"
              @click="$emit('jump', { number: fact.chapter, paragraph: fact.paragraph })"
            >
              查看原文
            </button>
          </div>
          <p>{{ fact.object ? fact.object + ' · ' : '' }}{{ fact.value }}</p>
          <p class="tip" v-if="fact.known_by?.length">限视角 · {{ fact.known_by.join('、') }}</p>
        </div>
        <div v-for="card in result.cards" :key="card.id" class="entry stack">
          <strong
            >{{ card.name }} {{ card.pronouns }} <small>第 {{ card.chapter }} 章起</small></strong
          >
          <p>{{ card.facts }} {{ card.voice }}</p>
        </div>
        <div class="entry stack" v-for="example in result.examples" :key="example.id">
          <div class="row between wrap">
            <strong>第 {{ example.chapter }} 章 · 已校译例</strong>
            <button class="small" @click="$emit('jump', { number: example.chapter, row: example.row })">
              查看原章
            </button>
          </div>
          <p>{{ example.zh }}</p>
          <p class="en">{{ example.en }}</p>
        </div>
      </div>
      <div class="stack tight">
        <strong>跨章原文 · {{ result.matches.length }} 个线索</strong>
        <p v-if="!result.matches.length" class="pair">
          没有匹配的片段。可以调整范围，或在人物卡里补充曾用名。
        </p>
        <details v-for="(item, i) in result.matches" class="entry" :key="item.term + i" :open="i === 0">
          <summary>
            <strong>{{ item.term }}</strong> ·
            <small>
              {{ sourceNames[item.source] || '线索' }} · {{ item.snippets.length }} 条
              {{ item.aliases.length ? ' · 别名 ' + item.aliases.join('、') : '' }}</small
            >
          </summary>
          <div class="stack tight">
            <p v-if="item.note">{{ item.note }}</p>
            <div class="pair stack tight" v-for="(snippet, j) in item.snippets" :key="j">
              <small :class="snippet.side === 'future' ? 'warn' : 'accent'"
                >{{ snippet.side === 'future' ? '后文' : '前文' }} · 第 {{ snippet.chapter }} 章</small
              >
              <p>{{ snippet.text }}</p>
            </div>
          </div>
        </details>
        <details v-if="result.rendered">
          <summary>按预算截取的检索内容 · {{ result.budget }} 字符</summary>
          <p class="pair tip">{{ result.rendered }}</p>
        </details>
      </div>
    </template>
  </div>
</template>
<style scoped>
.after-lookup {
  order: 1;
}
</style>
