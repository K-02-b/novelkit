<script setup>
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { Languages, Sparkles } from '@lucide/vue'
import { chapterTitle } from '../book'
import { taskLabels } from '../taskModels'

const modal = ref(null)
const task = ref(null)
const verbs = { translate: '翻译', retranslate: '重译', refine: '精修' }
const verb = computed(() => verbs[task.value.kind])
const title = computed(() => {
  if (task.value.overwrite) return '重新翻译整章'
  return verb.value + (task.value.count ? '选中 ' + task.value.count + ' 段' : '整章')
})
const feedback = ref('')
const length = computed(() => Array.from(feedback.value.trim()).length)
let answer

// Keep these notes separate from the book's persistent prompt snippets.
async function ask(options) {
  task.value = options
  feedback.value = ''
  await nextTick()
  if (!modal.value) return null
  modal.value.showModal()
  return new Promise((resolve) => {
    answer = resolve
  })
}
function finish(accepted) {
  if (accepted && length.value > 2000) return
  modal.value.close()
  answer?.(accepted ? feedback.value.trim() : null)
  answer = null
  feedback.value = ''
  task.value = null
}
onBeforeUnmount(() => answer?.(null))
defineExpose({ ask })
</script>

<template>
  <dialog ref="modal" aria-labelledby="translation-title" @cancel.prevent="finish(false)">
    <form v-if="task" class="section stack" @submit.prevent="finish(true)">
      <header class="stack tight">
        <h2 id="translation-title">{{ title }}</h2>
        <small>{{ chapterTitle(task.chapter) }} · {{ task.model }}</small>
      </header>
      <div class="stack tight">
        <div class="row between tight">
          <label for="translation-feedback">本次{{ verb }}意见</label>
          <small :class="{ warn: length > 2000 }">{{ length ? length + ' / 2000' : '选填' }}</small>
        </div>
        <textarea
          id="translation-feedback"
          v-model="feedback"
          rows="4"
          placeholder="例如，让对白更口语化，保留人物犹豫的语气。"
          autocomplete="off"
          aria-describedby="translation-note"
          :aria-invalid="length > 2000"
          @keydown.ctrl.enter.prevent="!$event.isComposing && finish(true)"
          @keydown.meta.enter.prevent="!$event.isComposing && finish(true)"
        />
        <small id="translation-note"
          >仅本次生效。长期要求可在「翻译选项 → 补充提示词 → {{ taskLabels[task.kind] }}」中设置。</small
        >
        <small v-if="length > 2000" role="alert" class="warn">请将意见缩短到 2000 字以内。</small>
      </div>
      <div v-if="task.overwrite || task.rebuild || task.autoRefine || task.observe" class="stack tight">
        <small v-if="task.overwrite" class="warn">将备份并替换现有译文。</small>
        <small v-if="task.rebuild">将重建本章自动生成的术语，保留手工指定的词条。</small>
        <small v-if="task.autoRefine">译后自动审校会额外调用模型 1 至 2 次，本次意见同样生效。</small>
        <small v-if="task.observe"
          >成功后会另发本章中文原文给当前模型提取剧情记忆草稿。模型可按需查阅前文记忆、待审线索和引句，可能产生额外费用。</small
        >
      </div>
      <div class="row between wrap">
        <small v-if="task.kind !== 'translate'"
          >{{ task.ignoreDraft ? '本次忽略初稿，' : '' }}修改前会备份原译文。</small
        >
        <div class="row tight">
          <button type="button" @click="finish(false)">取消</button>
          <button type="submit" class="primary" :disabled="length > 2000">
            <Sparkles v-if="task.kind === 'refine'" /><Languages v-else />开始{{ verb }}
          </button>
        </div>
      </div>
    </form>
  </dialog>
</template>

<style scoped>
header {
  overflow-wrap: anywhere;
}
label {
  color: var(--text);
  font-weight: 600;
}
textarea {
  width: 100%;
  min-height: 112px;
  resize: vertical;
  line-height: 1.6;
}
form > .row > .row {
  margin-inline-start: auto;
}
</style>
