<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { BookImage, BookOpen, BookOpenCheck, ChevronRight, Pencil, Trash2, X } from '@lucide/vue'
import { notify, post, refreshWorks, remove, workPath } from '../api'
import { bookRoute, remember, rememberAnalysis, renameLocalBook } from '../book'
import { job, running } from '../jobs'

const props = defineProps({ work: { type: Object, required: true } })
const emit = defineEmits(['close', 'changed'])
const dialog = ref(null)
const input = ref(null)
const cancel = ref(null)
const step = ref('menu')
const name = ref(props.work.name)
const busy = ref(false)
const error = ref('')
const inUse = computed(() => running.value && job.current?.work === props.work.name)
const canRename = computed(() => name.value.trim() && name.value.trim() !== props.work.name)
onMounted(() => dialog.value.showModal())

async function choose(action) {
  step.value = action
  await nextTick()
  if (action === 'rename') {
    input.value.focus()
    input.value.select()
  } else cancel.value.focus()
}

async function submit() {
  const rename = step.value === 'rename'
  if (busy.value || inUse.value || (rename ? !canRename.value : step.value !== 'trash')) return
  const old = props.work.name
  busy.value = true
  error.value = ''
  try {
    const result = rename
      ? await post(workPath(old, '/rename'), { name: name.value.trim() })
      : await remove(workPath(old))
    if (rename) renameLocalBook(old, result.work)
    else {
      remember(old, null)
      rememberAnalysis(old, null)
      rememberAnalysis(old, null, 'review')
    }
    await refreshWorks()
    emit('changed', rename ? result.work : null)
    dialog.value?.close()
    notify(rename ? '已改名为《' + result.work + '》' : '《' + old + '》已移至 ' + result.trash_path)
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <dialog
    ref="dialog"
    class="work-manager"
    aria-labelledby="manager-title"
    aria-describedby="managed-book"
    @cancel="busy && $event.preventDefault()"
    @close="emit('close')"
  >
    <div class="section stack">
      <div class="row between">
        <h2 id="manager-title">
          {{ step === 'menu' ? '作品管理' : step === 'rename' ? '重命名作品' : '移至回收站？' }}
        </h2>
        <button class="icon ghost" aria-label="关闭作品管理" :disabled="busy" @click="dialog.close()">
          <X />
        </button>
      </div>
      <div class="row">
        <img v-if="work.cover_url" :src="work.cover_url" class="book" alt="" />
        <div v-else class="book" :class="'cover-' + work.cover" aria-hidden="true">
          <BookOpen :size="21" />
        </div>
        <div class="flex">
          <h3 id="managed-book">{{ work.name }}</h3>
          <p class="muted">共 {{ work.chapters }} 章 · 已译 {{ work.chapters - work.pending }} 章</p>
        </div>
      </div>
      <p v-if="inUse" class="alert" role="status">
        这部作品有任务正在运行，完成后才能重命名或移至回收站。
      </p>
      <div v-if="step === 'menu'" class="stack tight">
        <RouterLink class="button" :to="bookRoute(work.name, 'analysis')">
          <BookOpenCheck />全书逐章分析<ChevronRight />
        </RouterLink>
        <RouterLink class="button" :to="bookRoute(work.name, 'cover')">
          <BookImage />总结与封面<ChevronRight />
        </RouterLink>
        <button :disabled="inUse" @click="choose('rename')"><Pencil />重命名作品<ChevronRight /></button>
        <button class="danger" :disabled="inUse" @click="choose('trash')">
          <Trash2 />移至回收站<ChevronRight />
        </button>
      </div>
      <form v-else class="stack" @submit.prevent="submit">
        <label v-if="step === 'rename'"
          >新作品名
          <input
            ref="input"
            v-model="name"
            required
            maxlength="64"
            :disabled="busy"
            @input="error = ''"
          />
        </label>
        <p v-else>
          整本书的原文、译文、术语和剧情记忆都会移至回收站。需要恢复时，请从工作区的
          <code>.trash/</code> 目录手动移回。
        </p>
        <p v-if="error" class="alert" role="alert">{{ error }}</p>
        <div class="row wrap">
          <button ref="cancel" type="button" :disabled="busy" @click="dialog.close()">取消</button>
          <button v-if="step === 'rename'" class="primary" :disabled="busy || inUse || !canRename">
            {{ busy ? '保存中…' : '保存名称' }}
          </button>
          <button v-else class="danger" :disabled="busy || inUse">
            {{ busy ? '移动中…' : '确认移至回收站' }}
          </button>
        </div>
      </form>
    </div>
  </dialog>
</template>

<style scoped>
.work-manager {
  width: min(400px, 94vw);
  overflow-wrap: anywhere;
}
.work-manager h3 {
  font-size: 17px;
}
.work-manager .muted {
  font-size: 13px;
}
.work-manager img.book {
  height: auto;
  aspect-ratio: 2 / 3;
  object-fit: cover;
}
.work-manager .tight :is(button, .button) {
  min-height: 48px;
  gap: 12px;
}
.work-manager .tight svg:last-child {
  margin-left: auto;
  color: var(--muted);
}
.work-manager form .row {
  justify-content: flex-end;
}
</style>
