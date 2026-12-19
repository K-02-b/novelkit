<script setup>
import { computed, nextTick, onMounted, ref, onScopeDispose } from 'vue'
import {
  BookImage,
  BookOpen,
  BookOpenCheck,
  ChevronRight,
  Pencil,
  Trash2,
  X,
  BookA,
  NotebookPen,
  SlidersHorizontal,
  ListChecks,
  Network,
  Languages,
} from '@lucide/vue'
import { notify, post, refreshWorks, remove, workPath } from '../api'
import { bookRoute, forgetLocalBook, renameLocalBook } from '../book'
import { useRouter } from 'vue-router'
import { analysisRoute } from '../workSections'
import { job, running } from '../jobs'

const props = defineProps({ work: { type: Object, required: true } })
const emit = defineEmits(['close', 'changed'])
const router = useRouter()
const nameKey = props.work.name
const tools = [
  ['全书逐章分析', BookOpenCheck, analysisRoute(nameKey), '从原文提取剧情记忆'],
  ['翻译规划', Languages, analysisRoute(nameKey, 'plan'), '人物全局分析、术语审定'],
  ['审核中心', ListChecks, analysisRoute(nameKey, 'queue'), '剧情、人物与术语的人工和 AI 审核'],
  ['记忆管理', Network, analysisRoute(nameKey, 'memory'), '记忆树、卡片与译例、时间线、全书校对'],
]
const resources = [
  ['翻译选项', SlidersHorizontal, bookRoute(nameKey, 'options')],
  ['作品术语库', BookA, bookRoute(nameKey, 'glossary')],
  [
    '文风参考',
    NotebookPen,
    {
      name: 'styles',
      query: {
        work: nameKey,
        chapter:
          router.currentRoute.value.params.num ||
          (props.work.next_pending ?? props.work.last ?? props.work.first_translated ?? undefined),
      },
    },
  ],
  ['总结与封面', BookImage, bookRoute(nameKey, 'cover')],
]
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
// Close even when the user picked the section that is already open.
onScopeDispose(
  router.afterEach(() => {
    if (!busy.value) dialog.value?.close()
  }),
)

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
    // Run the editor's leave guard before moving its files. If the user
    // declines, the same editor and the book on disk are both untouched.
    if (router.currentRoute.value.name !== 'overview' && (await router.push({ name: 'overview' }))) {
      dialog.value?.close()
      return
    }
    const result = rename
      ? await post(workPath(old, '/rename'), { name: name.value.trim() })
      : await remove(workPath(old))
    if (rename) renameLocalBook(old, result.work)
    else forgetLocalBook(old)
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
        <div v-else class="book" :class="'cover-' + (work.cover ?? 0)" aria-hidden="true">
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
      <template v-if="step === 'menu'">
        <nav class="work-tools" aria-label="全书功能">
          <RouterLink v-for="[title, icon, to, note] in tools" :key="title" :to="to" :aria-label="title">
            <component :is="icon" />
            <div class="flex">
              <strong>{{ title }}</strong
              ><small>{{ note }}</small>
            </div>
            <ChevronRight />
          </RouterLink>
        </nav>
        <nav class="work-resources" aria-label="翻译与素材">
          <RouterLink v-for="[title, icon, to] in resources" :key="title" :to="to">
            <component :is="icon" />{{ title }}
          </RouterLink>
        </nav>
        <div class="administration row between wrap tight">
          <button class="ghost" :disabled="inUse" @click="choose('rename')"><Pencil />重命名作品</button>
          <button class="danger ghost" :disabled="inUse" @click="choose('trash')">
            <Trash2 />移至回收站
          </button>
        </div>
      </template>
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
  width: min(462px, 94vw);
  max-height: 94dvh;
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
.work-tools {
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--field);
}
.work-tools a,
.work-resources a {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 14px;
}
.work-tools a + a {
  border-top: 1px solid var(--line);
}
.work-tools small {
  display: block;
  line-height: 1.45;
}
.work-tools svg:first-child {
  color: var(--accent);
}
.work-tools svg:last-child,
.work-resources svg {
  color: var(--muted);
}
.work-resources {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px;
}
.work-resources a {
  border-radius: 8px;
  padding-block: 9px;
}
.work-manager nav a:hover {
  background: var(--lift);
  color: var(--ink);
}
.administration {
  padding-top: 10px;
  border-top: 1px solid var(--line);
}
@media (max-width: 450px) {
  .work-manager .section {
    padding: 14px;
    gap: 12px;
  }
  .work-tools a,
  .work-resources a,
  .administration button {
    gap: 7px;
    padding-inline: 7px;
  }
}
.work-manager form .row {
  justify-content: flex-end;
}
</style>
