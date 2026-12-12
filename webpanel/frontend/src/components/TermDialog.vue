<script setup>
import { onMounted, ref, reactive, computed, watch } from 'vue'
import { X, Trash2, Save } from '@lucide/vue'
import { workPath, post, remove, request, notify, refreshWorks } from '../api'
import { categories, scopes, chapterTitle } from '../book'
const props = defineProps({ work: String, initial: { type: Object, default: () => ({}) } })
const emit = defineEmits(['close', 'saved', 'stale'])
const modal = ref(null)
const editing = !!props.initial.scope
const path = props.work ? workPath(props.work, '/glossary') : '/api/glossary/global'
const form = reactive({
  term: props.initial.term || '',
  translation: props.initial.translation || '',
  category: props.initial.category || 'fixed_terms',
  context: props.initial.context || '',
  scope:
    props.initial.scope || (!props.work ? 'global' : props.initial.chapter != null ? 'chapter' : 'work'),
  chapter: props.initial.chapter ?? 1,
  force: false,
})
const origin = computed(() =>
  form.scope === 'chapter' ? chapterTitle(form.chapter) : scopes[form.scope],
)
const error = ref('')
const hint = ref('')
const pending = ref(false)
const conflict = ref(false)
onMounted(() => {
  modal.value.showModal()
})
watch(
  () => form.term,
  (term, _, cleanup) => {
    hint.value = ''
    if (editing || !term.trim()) return
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      try {
        const data = await request(path + '/lookup?term=' + encodeURIComponent(term.trim()), {
          signal: controller.signal,
        })
        if (data.found)
          hint.value = `已有译法 · ${data.chapter != null && data.chapter >= 0 ? chapterTitle(data.chapter) : scopes[data.source]} · ${data.value}`
      } catch {
        /* Lookup is advisory. Save rechecks conflicts. */
      }
    }, 240)
    cleanup(() => {
      clearTimeout(timer)
      controller.abort()
    })
  },
  { immediate: true },
)
watch(
  () => [form.term, form.category, form.scope, form.context, form.chapter],
  () => {
    conflict.value = false
    form.force = false
    error.value = ''
  },
)
async function submit(deleting = false) {
  if (pending.value) return
  if (
    deleting &&
    !confirm(
      `删除${origin.value}中的「${form.term}」${form.context ? '（' + form.context + '）' : ''}？其他章节和语境不会被删除。`,
    )
  )
    return
  pending.value = true
  error.value = ''
  const payload = {
    ...form,
    expected_value: editing ? props.initial.translation : undefined,
    context: form.category === 'contextual_terms' ? form.context : '',
    chapter: form.scope === 'chapter' ? form.chapter : null,
  }
  try {
    const result = await (deleting ? remove : post)(path + '/term', payload)
    notify(result.message)
    refreshWorks()
    emit('saved')
  } catch (e) {
    if (e.status === 409) emit('stale')
    conflict.value = !!e.data?.conflict
    error.value = e.message
  } finally {
    pending.value = false
  }
}
</script>
<template>
  <dialog
    ref="modal"
    aria-labelledby="term-title"
    @cancel.prevent="!pending && $emit('close')"
    @click.self="!pending && $emit('close')"
  >
    <form class="section stack" @submit.prevent="submit()">
      <div class="row between">
        <h2 id="term-title">{{ editing ? '编辑词条' : '指定术语' }}</h2>
        <button
          type="button"
          class="icon ghost"
          aria-label="关闭"
          :disabled="pending"
          @click="$emit('close')"
        >
          <X />
        </button>
      </div>
      <fieldset class="stack" :disabled="pending">
        <div class="row wrap">
          <label class="flex"
            >作用范围
            <select v-model="form.scope" :disabled="editing || !work">
              <option v-for="(label, id) in scopes" :key="id" :value="id">{{ label }}</option>
            </select>
          </label>
          <label v-if="form.scope === 'chapter'"
            >登记章节<input
              v-model.number="form.chapter"
              type="number"
              required
              step="1"
              min="0"
              :disabled="editing"
              class="numeric"
          /></label>
          <label class="flex"
            >类别
            <select v-model="form.category" :disabled="editing">
              <option v-for="(label, id) in categories" :key="id" :value="id">{{ label }}</option>
            </select>
          </label>
        </div>
        <p class="quiet">
          {{
            {
              work: '这本书优先采用这里的译法，覆盖同一条全局记录。',
              global: '适用于所有作品。每本书可以单独指定译法。',
              chapter: '从登记章开始生效。修改已确立的译法会回写首次登记的章节。',
            }[form.scope]
          }}
        </p>
        <label
          >原词<input
            v-model.trim="form.term"
            :readonly="editing"
            required
            :autofocus="!editing"
            placeholder="原文中的词句"
        /></label>
        <label v-if="form.category === 'contextual_terms'"
          >语境<input
            v-model.trim="form.context"
            :readonly="editing"
            required
            placeholder="说明适用的含义或场景"
        /></label>
        <p v-if="hint" class="quiet">{{ hint }}</p>
        <label
          >{{ form.category.endsWith('terms') ? '译法' : '译法或说明'
          }}<textarea required v-model.trim="form.translation" rows="3" :autofocus="editing" />
        </label>
        <p v-if="error" class="alert" role="alert">{{ error }}</p>
        <label class="check" v-if="editing || conflict"
          ><input type="checkbox" v-model="form.force" />允许覆盖已有译法</label
        >
        <div class="row wrap">
          <button type="button" v-if="editing" class="danger" @click="submit(true)">
            <Trash2 />删除词条
          </button>
          <span class="flex" />
          <button type="button" @click="$emit('close')">取消</button>
          <button class="primary" type="submit"><Save />保存词条</button>
        </div>
      </fieldset>
    </form>
  </dialog>
</template>
