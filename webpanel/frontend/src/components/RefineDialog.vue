<script setup>
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { Sparkles } from '@lucide/vue'
import { chapterTitle } from '../book'

const modal = ref(null)
const task = ref(null)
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
  <dialog ref="modal" aria-labelledby="refine-title" @cancel.prevent="finish(false)">
    <form v-if="task" class="section stack" @submit.prevent="finish(true)">
      <header class="stack tight">
        <h2 id="refine-title">{{ task.count ? '精修选中 ' + task.count + ' 段' : '精修整章' }}</h2>
        <small>{{ chapterTitle(task.chapter) }} · {{ task.model }}</small>
      </header>
      <div class="stack tight">
        <div class="row between tight">
          <label for="refine-feedback">本次精修意见</label>
          <small :class="{ warn: length > 2000 }">{{ length ? length + ' / 2000' : '选填' }}</small>
        </div>
        <textarea
          id="refine-feedback"
          v-model="feedback"
          rows="4"
          placeholder="例如，让这段对白更口语化，保留人物犹豫的语气。"
          aria-describedby="refine-note"
          :aria-invalid="length > 2000"
          @keydown.ctrl.enter.prevent="!$event.isComposing && finish(true)"
          @keydown.meta.enter.prevent="!$event.isComposing && finish(true)"
        />
        <small id="refine-note">仅本次生效。长期要求可在「翻译选项 → 补充提示词 → 精修」中设置。</small>
        <small v-if="length > 2000" role="alert" class="warn">请将意见缩短到 2000 字以内。</small>
      </div>
      <div class="row between wrap">
        <small>{{ task.ignoreDraft ? '本次忽略初稿，' : '' }}修改前会备份原译文。</small>
        <div class="row tight">
          <button type="button" @click="finish(false)">取消</button>
          <button type="submit" class="primary" :disabled="length > 2000"><Sparkles />开始精修</button>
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
