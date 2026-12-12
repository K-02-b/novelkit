<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { Copy, Save, X } from '@lucide/vue'
import { post, workPath } from '../api'
import { chapterTitle } from '../book'
import { copyText } from '../text'
const props = defineProps({ work: String, chapter: Object, number: Number })
const emit = defineEmits(['close', 'saved'])
// Keep the revision that the user actually saw, even if a job finishes meanwhile.
const { num, version, rows } = props.chapter
const row = rows[props.number - 1]
const initial = row.en_parts.join('\n')
const text = ref(initial)
const modal = ref(null)
const field = ref(null)
const busy = ref(false)
const error = ref('')
const stale = ref(false)
const copied = ref(false)
const changed = computed(() => text.value.trim() !== initial)
function allow() {
  return !busy.value && (!changed.value || confirm('放弃本段未保存的译文吗？'))
}
function close() {
  if (allow()) emit('close')
}
function warn(event) {
  if (changed.value || busy.value) {
    event.preventDefault()
    event.returnValue = ''
  }
}
onBeforeRouteLeave(allow)
onBeforeRouteUpdate(allow)
onMounted(() => {
  modal.value.showModal()
  field.value.focus()
  window.addEventListener('beforeunload', warn)
})
onBeforeUnmount(() => {
  modal.value.close()
  window.removeEventListener('beforeunload', warn)
})
async function copy() {
  try {
    await copyText(text.value)
    copied.value = true
  } catch {
    field.value.select()
    error.value = '已选中草稿，请手动复制。'
  }
}
async function save() {
  if (busy.value || !changed.value || !text.value.trim() || stale.value) return
  busy.value = true
  error.value = ''
  try {
    const data = await post(workPath(props.work, '/chapter/' + num + '/row'), {
      version,
      row: props.number,
      text: text.value,
    })
    emit('saved', data)
  } catch (e) {
    error.value = e.message
    stale.value = e.status === 409
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <dialog ref="modal" class="row-editor" aria-labelledby="edit-row-title" @cancel.prevent="close">
    <form class="stack section" @submit.prevent="save">
      <div class="row between">
        <h2 id="edit-row-title">{{ chapterTitle(num) }} · 第 {{ number }} 行</h2>
        <button
          type="button"
          class="ghost icon"
          aria-label="关闭段落编辑"
          :disabled="busy"
          @click="close"
        >
          <X />
        </button>
      </div>
      <p v-if="row.zh_parts.length" lang="zh" class="row-source">{{ row.zh_parts.join('\n') }}</p>
      <label
        >本段译文
        <textarea
          ref="field"
          lang="en"
          rows="6"
          v-model="text"
          :readonly="busy"
          @input="copied = false"
          @keydown.ctrl.s.prevent="save"
          @keydown.meta.s.prevent="save"
        />
      </label>
      <p v-if="error" class="alert" role="alert">{{ error }}</p>
      <p class="quiet" v-else>只修改这一行，换行可拆段。保存前会备份本章译文。</p>
      <div class="row between wrap">
        <button type="button" class="ghost" :disabled="busy" @click="close">取消</button>
        <button v-if="error" type="button" @click="copy">
          <Copy />{{ copied ? '已复制' : '复制草稿' }}
        </button>
        <button v-if="!stale" type="submit" class="primary" :disabled="busy || !changed || !text.trim()">
          <Save />{{ busy ? '保存中…' : '保存本段' }}
        </button>
      </div>
    </form>
  </dialog>
</template>
