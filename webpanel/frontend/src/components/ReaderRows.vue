<script setup>
import { ref, watch, onMounted, onBeforeUnmount, computed, nextTick } from 'vue'
import { MessageSquareText, X } from '@lucide/vue'
import { cleanSelection } from '../text'
import Passage from './Passage.vue'
const props = defineProps({
  rows: Array,
  mode: String,
  query: String,
  matcher: Object,
  chosen: Set,
  picking: Boolean,
  fresh: Set,
  size: Number,
})
const emit = defineEmits(['toggle', 'matches'])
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
  if (e.key === 'Escape') dismiss()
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
  hit.scrollIntoView({ block: 'center' })
  emit('matches', active.value + 1, matches.length)
}
defineExpose({ jump })
watch(() => [props.rows, props.query, props.mode, props.matcher], resetMatches, { flush: 'post' })
const events = [
  ['click', dismiss],
  ['keydown', onKey],
  ['resize', dismiss],
  ['scroll', dismiss, true],
]
onMounted(() => {
  resetMatches()
  events.forEach((args) => window.addEventListener(...args))
})
onBeforeUnmount(() => events.forEach((args) => window.removeEventListener(...args)))
</script>
<template>
  <div
    id="reader-body"
    ref="body"
    :class="['reader-body', mode]"
    :style="{ '--size': size + 'px' }"
    @copy="cleanCopy"
  >
    <article
      v-for="(row, i) in rows"
      :key="i"
      class="parallel"
      :class="{ picked: chosen.has(i + 1), fresh: fresh.has(i) }"
      :data-row="i + 1"
    >
      <div class="gutter">
        <label v-if="picking && row.zh_parts.length" class="pick" :title="'选择第 ' + (i + 1) + ' 行'">
          <input
            type="checkbox"
            :aria-label="'选择第 ' + (i + 1) + ' 行'"
            :checked="chosen.has(i + 1)"
            @change="$emit('toggle', i + 1)"
          />
        </label>
        <span>{{ i + 1 }}</span>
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
