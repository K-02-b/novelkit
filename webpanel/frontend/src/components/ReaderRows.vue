<script setup>
import { ref, watch, onMounted, onBeforeUnmount, computed, nextTick } from 'vue'
import { MessageSquareText, X, Check } from '@lucide/vue'
import { cleanSelection } from '../text'
import Passage from './Passage.vue'
const props = defineProps({
  rows: Array,
  toolbar: HTMLElement,
  mode: String,
  query: String,
  matcher: Object,
  chosen: Set,
  picking: Boolean,
  changes: Map,
  comparing: Boolean,
  selectable: Boolean,
  size: Number,
  focusRow: Number,
})
const emit = defineEmits(['toggle', 'matches', 'selection'])
const body = ref(null)
const tip = ref(null)
const bubble = ref(null)
const position = ref({})
const active = ref(-1)
const sides = computed(() => (props.mode === 'both' ? ['zh', 'en'] : [props.mode]))
let matches = []
function dismiss() {
  tip.value = null
}
function hide() {
  if (!tip.value?.pinned) dismiss()
}
async function show(e, item, pinned = false) {
  if (!pinned && (tip.value?.pinned || e.pointerType === 'touch')) return
  if (pinned && tip.value?.pinned && tip.value.target === e.currentTarget) {
    dismiss()
    return
  }
  const rect = e.currentTarget.getBoundingClientRect()
  tip.value = { item, pinned, target: e.currentTarget }
  await nextTick()
  if (!bubble.value) return
  const { width, height } = bubble.value.getBoundingClientRect()
  const x = Math.max(10, Math.min(rect.left, window.innerWidth - width - 10))
  const y =
    rect.bottom + height + 16 < window.innerHeight ? rect.bottom + 8 : Math.max(8, rect.top - height - 8)
  position.value = { left: x + 'px', top: y + 'px' }
}
function onKey(e) {
  if (e.key === 'Escape' && tip.value) {
    e.preventDefault()
    dismiss()
  }
}
function selectionChanged() {
  const selection = window.getSelection()
  if (!selection?.rangeCount || selection.isCollapsed) return emit('selection', '')
  const root = selection.getRangeAt(0).commonAncestorContainer
  const element = root.nodeType === Node.ELEMENT_NODE ? root : root.parentElement
  if (!body.value.contains(element) || !element?.closest('.zh p')) return emit('selection', '')
  const text = selection.toString().trim()
  emit('selection', /[\u3400-\u9fff]/.test(text) && !text.includes('\n') ? text : '')
}
function cleanCopy(event) {
  const selection = window.getSelection()
  if (
    !event.clipboardData ||
    !selection?.rangeCount ||
    selection.isCollapsed ||
    !body.value.contains(selection.getRangeAt(0).commonAncestorContainer)
  )
    return
  const text = cleanSelection(selection.toString())
  if (text) {
    event.clipboardData.setData('text/plain', text)
    event.preventDefault()
  }
}
function resetMatches() {
  dismiss()
  matches[active.value]?.classList.remove('current')
  active.value = -1
  matches = [...body.value.querySelectorAll('mark')]
  emit('matches', 0, matches.length)
}
function jump(step) {
  if (!matches.length) return
  matches[active.value]?.classList.remove('current')
  active.value =
    active.value < 0
      ? step < 0
        ? matches.length - 1
        : 0
      : (active.value + step + matches.length) % matches.length
  const hit = matches[active.value]
  hit.classList.add('current')
  reveal(hit)
  emit('matches', active.value + 1, matches.length)
}
// Center within the available reading space, including wrapped mobile search
// controls and the selection dock. Start a very long paragraph at its first line.
const inset = ref(0)
watch(
  () => props.toolbar,
  (bar, _, cleanup) => {
    if (!bar) return
    const measure = () => {
      inset.value = bar.offsetHeight + 8
    }
    const observer = new ResizeObserver(measure)
    observer.observe(bar)
    measure()
    cleanup(() => observer.disconnect())
  },
  { immediate: true },
)
function topInset() {
  return props.toolbar ? props.toolbar.offsetHeight + 8 : inset.value
}
function reveal(element) {
  if (!element) return
  const top = topInset()
  const bottom =
    document.querySelector('.reader-dock')?.getBoundingClientRect().top ?? window.innerHeight
  const rect = element.getBoundingClientRect()
  const space = Math.max(0, bottom - top - rect.height)
  window.scrollBy(0, rect.top - top - space / 2)
}
function locate(number) {
  reveal(body.value?.querySelector(`[data-row="${number}"]`))
}
// Store a visible row and its offset, not the whole chapter or a page height
// that changes as the controls open and close.
function anchor() {
  const container = body.value
  const top = topInset()
  if (!container || container.getBoundingClientRect().top > top + 20) return
  const row = [...container.children].find((el) => el.getBoundingClientRect().bottom > top)
  if (row) return { number: Number(row.dataset.row), top: row.getBoundingClientRect().top }
}
function restore(point) {
  if (!point) return
  const row = body.value?.children[point.number - 1]
  if (row) window.scrollBy(0, row.getBoundingClientRect().top - point.top)
}
function showAbove(number, bottom) {
  const rect = body.value?.children[number - 1]?.getBoundingClientRect()
  const top = topInset()
  if (rect && rect.bottom > bottom - 8 && rect.top > top)
    window.scrollBy(0, Math.min(rect.bottom - bottom + 8, rect.top - top))
}
defineExpose({ jump, locate, anchor, restore, showAbove })
watch(() => [props.rows, props.query, props.mode, props.matcher], resetMatches, { flush: 'post' })
const events = [
  ['click', dismiss],
  ['keydown', onKey],
  ['resize', dismiss],
  ['scroll', dismiss, true],
]
onMounted(() => {
  resetMatches()
  document.addEventListener('selectionchange', selectionChanged)
  events.forEach((args) => window.addEventListener(...args))
})
onBeforeUnmount(() => {
  document.removeEventListener('selectionchange', selectionChanged)
  events.forEach((args) => window.removeEventListener(...args))
})
</script>
<template>
  <div
    id="reader-body"
    ref="body"
    :class="['reader-body', mode, { picking }]"
    :style="{ '--size': size + 'px', '--reader-inset': inset + 'px' }"
    @copy="cleanCopy"
  >
    <article
      v-for="(row, i) in rows"
      :key="i"
      class="parallel"
      :class="{ picked: chosen.has(i + 1), fresh: changes.has(i + 1), reviewing: focusRow === i + 1 }"
      :data-row="i + 1"
    >
      <div class="gutter">
        <label
          v-if="selectable && row.zh_parts.length"
          class="pick"
          :title="'选择第 ' + (i + 1) + ' 行进行校稿'"
        >
          <input
            type="checkbox"
            :aria-label="'选择第 ' + (i + 1) + ' 行'"
            :checked="chosen.has(i + 1)"
            @change="$emit('toggle', i + 1)"
          />
          <span>{{ i + 1 }}</span>
          <Check v-if="chosen.has(i + 1)" :size="12" />
        </label>
        <span v-else>{{ i + 1 }}</span>
        <button
          v-if="row.note"
          class="note ghost icon"
          :class="{ changed: row.note.changed }"
          aria-label="精修批注"
          @pointerenter="show($event, row.note)"
          @pointerleave="hide"
          @click.stop="show($event, row.note, true)"
        >
          <MessageSquareText :size="15" />
        </button>
      </div>
      <div v-for="side of sides" :class="['passage', side]" :key="side">
        <div v-if="side === 'en' && comparing && changes.has(i + 1)" class="old-text">
          <small>{{ changes.get(i + 1) == null ? '原文分组已改变，请核对上下段' : '修改前' }}</small>
          <p v-if="changes.get(i + 1) != null">{{ changes.get(i + 1) || '此行无译文' }}</p>
        </div>
        <Passage
          v-for="(text, j) of row[side + '_parts']"
          :key="j"
          :text="text"
          :side="side"
          :query="query"
          :matcher="matcher?.[side]"
          @tip="show"
          @hide="hide"
        />
        <span v-if="!row[side + '_parts'].length" class="gap">{{
          side === 'zh' ? '缺少原文' : '待翻译'
        }}</span>
      </div>
    </article>
  </div>
  <Teleport to="body">
    <div ref="bubble" v-if="tip" class="tooltip" role="tooltip" :style="position" @click.stop>
      <button v-if="tip.pinned" class="ghost icon" aria-label="关闭提示" @click="dismiss">
        <X :size="14" />
      </button>
      <template v-if="tip.item.term">
        <strong>{{ tip.item.term }}</strong>
        <p>{{ tip.item.translation }}</p>
        <small class="warn" v-if="tip.item.missing">本章译文未匹配到登记的译法</small>
      </template>
      <template v-else>
        <strong>{{ tip.item.changed ? '精修说明' : '保留原译' }}</strong>
        <p>{{ tip.item.reason || '没有附加说明' }}</p>
      </template>
    </div>
  </Teleport>
</template>
