<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { Check, RefreshCw } from '@lucide/vue'
import { filterModels, highlightParts, capabilitySummary } from '../profiles'

const props = defineProps({
  modelValue: { type: String, default: '' },
  options: { type: Array, default: () => [] },
  capabilities: { type: Object, default: () => ({}) },
  placeholder: { type: String, default: '输入关键字搜索或填写模型 ID' },
  ariaLabel: { type: String, default: '当前模型' },
  disabled: { type: Boolean, default: false },
  maxlength: { type: [Number, String], default: 256 },
  defaultLabel: String,
  following: Boolean,
  refreshable: Boolean,
  refreshing: Boolean,
  allowCustom: { type: Boolean, default: true },
  commitOnInput: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'refresh', 'default'])
const refreshTitle = computed(() => '重新拉取' + props.ariaLabel + '列表')
function refresh() {
  closeMenu()
  emit('refresh')
}

const rootRef = ref(null)
const inputRef = ref(null)
const listRef = ref(null)
const open = ref(false)
const editing = ref(false)
const query = ref(props.modelValue || '')
const activeIndex = ref(-1)
const listboxId = `model-combo-${Math.random().toString(36).slice(2, 9)}`

watch(
  () => props.modelValue,
  (val) => {
    const next = val || ''
    if (!open.value || !editing.value) {
      query.value = next
    } else if (props.commitOnInput && next !== query.value) {
      query.value = next
    }
  },
)

// null is an action, never a synthetic provider model ID.
const filtered = computed(() => {
  const values = filterModels(props.options, query.value, { filtering: editing.value })
  if (props.defaultLabel && (!editing.value || '默认'.includes(query.value.trim()))) values.unshift(null)
  return values
})
const selected = computed(() => (props.following ? null : props.modelValue))
const hints = computed(() =>
  Object.fromEntries(props.options.map((id) => [id, capabilitySummary(props.capabilities[id], true)])),
)
const trimmedQuery = computed(() => query.value.trim())
const showCustomOption = computed(
  () =>
    props.allowCustom &&
    editing.value &&
    Boolean(trimmedQuery.value) &&
    !props.options.includes(trimmedQuery.value),
)
const entries = computed(() => {
  const list = filtered.value.map((value) => ({ type: 'option', value }))
  if (showCustomOption.value) {
    list.push({ type: 'custom', value: trimmedQuery.value })
  }
  return list
})

function scrollActiveIntoView() {
  nextTick(() => {
    const el = listRef.value?.querySelector('[data-active="true"]')
    el?.scrollIntoView({ block: 'nearest' })
  })
}

function openMenu(initialEditing = false) {
  if (props.disabled) return
  open.value = true
  editing.value = initialEditing
  if (!initialEditing) {
    const curIdx = filtered.value.indexOf(selected.value)
    activeIndex.value = curIdx >= 0 ? curIdx : entries.value.length ? 0 : -1
  } else {
    activeIndex.value = entries.value.length ? 0 : -1
  }
  scrollActiveIntoView()
}

function closeMenu({ restore = true } = {}) {
  open.value = false
  if (restore && !props.commitOnInput) {
    query.value = props.modelValue || ''
  }
  editing.value = false
  activeIndex.value = -1
}

function onFocus() {
  openMenu(false)
}

function onInput(event) {
  const val = event.target.value
  query.value = val
  editing.value = true
  if (!open.value) open.value = true
  activeIndex.value = entries.value.length ? 0 : -1
  if (props.commitOnInput) {
    emit('update:modelValue', val.trim())
  }
}

function pick(value) {
  if (value === null) {
    closeMenu()
    emit('default')
    return
  }
  const chosen = String(value || '').trim()
  query.value = chosen
  editing.value = false
  open.value = false
  activeIndex.value = -1
  emit('update:modelValue', chosen)
}

function clearAndFocus() {
  if (props.disabled) return
  query.value = ''
  editing.value = true
  open.value = true
  activeIndex.value = entries.value.length ? 0 : -1
  if (props.commitOnInput) {
    emit('update:modelValue', '')
  }
  nextTick(() => inputRef.value?.focus())
}

function toggleOpen() {
  if (props.disabled) return
  if (open.value) {
    closeMenu({ restore: true })
  } else {
    inputRef.value?.focus()
    openMenu(false)
  }
}

function onBlur() {
  // Mousedown on menu items uses .prevent, so blur only fires when leaving the combobox.
  if (!open.value) return
  if (props.commitOnInput) {
    closeMenu({ restore: false })
    return
  }
  const trimmed = trimmedQuery.value
  if (!trimmed) {
    closeMenu({ restore: true })
    return
  }
  if (editing.value && props.options.includes(trimmed)) {
    pick(trimmed)
    return
  }
  closeMenu({ restore: true })
}

function onKeydown(event) {
  if (props.disabled) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (!open.value) {
      openMenu(editing.value)
      return
    }
    if (!entries.value.length) return
    activeIndex.value = (activeIndex.value + 1) % entries.value.length
    scrollActiveIntoView()
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (!open.value) {
      openMenu(editing.value)
      return
    }
    if (!entries.value.length) return
    activeIndex.value = activeIndex.value <= 0 ? entries.value.length - 1 : activeIndex.value - 1
    scrollActiveIntoView()
  } else if (event.key === 'Enter') {
    if (!open.value) return
    event.preventDefault()
    if (activeIndex.value >= 0 && entries.value[activeIndex.value]) {
      pick(entries.value[activeIndex.value].value)
    } else if (entries.value.length === 1) {
      pick(entries.value[0].value)
    } else if (props.allowCustom && trimmedQuery.value) {
      pick(trimmedQuery.value)
    }
  } else if (event.key === 'Escape') {
    if (!open.value) return
    event.preventDefault()
    closeMenu({ restore: true })
  }
}

function onDocumentMouseDown(event) {
  if (!open.value) return
  if (rootRef.value && !rootRef.value.contains(event.target)) {
    closeMenu({ restore: !props.commitOnInput })
  }
}

onMounted(() => document.addEventListener('mousedown', onDocumentMouseDown))
onBeforeUnmount(() => document.removeEventListener('mousedown', onDocumentMouseDown))
</script>

<template>
  <div ref="rootRef" class="model-combo">
    <div class="combo-control">
      <input
        ref="inputRef"
        type="text"
        role="combobox"
        autocomplete="off"
        spellcheck="false"
        class="combo-input"
        :aria-label="ariaLabel"
        :aria-expanded="open"
        :aria-controls="listboxId"
        aria-autocomplete="list"
        :disabled="disabled"
        :maxlength="maxlength"
        :placeholder="placeholder"
        :value="query"
        @focus="onFocus"
        @click="!open && openMenu(false)"
        @input="onInput"
        @blur="onBlur"
        @keydown="onKeydown"
      />
      <span class="combo-adornments">
        <span
          v-if="query && !disabled"
          class="combo-clear"
          title="清空并搜索"
          aria-label="清空模型搜索"
          @mousedown.prevent.stop="clearAndFocus"
          @click.prevent.stop
          >×</span
        >
        <span
          class="combo-arrow"
          :class="{ open }"
          aria-hidden="true"
          @mousedown.prevent.stop="toggleOpen"
          @click.prevent.stop
          >▾</span
        >
      </span>
    </div>
    <button
      v-if="refreshable"
      type="button"
      class="icon combo-refresh"
      :title="refreshTitle"
      :aria-label="refreshTitle"
      :aria-busy="refreshing"
      :disabled="disabled || refreshing"
      @mousedown.prevent
      @click="refresh"
    >
      <RefreshCw :class="{ spin: refreshing }" />
    </button>
    <div
      v-if="open"
      :id="listboxId"
      ref="listRef"
      class="combo-menu"
      role="listbox"
      :aria-label="ariaLabel + '选项'"
    >
      <div
        v-for="(item, idx) in filtered"
        :key="item"
        :aria-label="item === null ? '默认' : undefined"
        role="option"
        class="combo-option"
        :class="{
          selected: item === selected,
          active: idx === activeIndex,
        }"
        :aria-selected="item === selected"
        :data-value="item"
        :data-active="idx === activeIndex"
        @mousedown.prevent.stop="pick(item)"
        @click.prevent.stop
        @mouseenter="activeIndex = idx"
      >
        <span class="combo-label">
          <template
            v-for="(part, pIdx) in highlightParts(item ?? '默认', editing ? query : '')"
            :key="pIdx"
          >
            <mark v-if="part.match" class="combo-mark">{{ part.text }}</mark>
            <template v-else>{{ part.text }}</template>
          </template>
          <small v-if="item === null" class="combo-meta">{{ defaultLabel }}</small>
          <small v-else-if="hints[item]" class="combo-meta">{{ hints[item] }}</small>
        </span>
        <Check v-if="item === selected" :size="15" class="combo-check" />
      </div>
      <div v-if="!filtered.length" class="combo-empty">
        {{ options.length ? '无匹配模型' : '暂无已拉取模型，可直接输入自定义 ID' }}
      </div>
      <div
        v-if="showCustomOption"
        role="option"
        class="combo-option combo-custom"
        :class="{ active: filtered.length === activeIndex }"
        :aria-selected="false"
        :data-value="trimmedQuery"
        :data-active="filtered.length === activeIndex"
        @mousedown.prevent.stop="pick(trimmedQuery)"
        @click.prevent.stop
        @mouseenter="activeIndex = filtered.length"
      >
        <span class="combo-label"
          >使用自定义模型：<strong>{{ trimmedQuery }}</strong></span
        >
      </div>
    </div>
  </div>
</template>

<style scoped>
.model-combo {
  position: relative;
  display: flex;
  gap: 6px;
  align-items: center;
  width: 100%;
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
}
button.combo-refresh {
  height: 40px;
  width: 40px;
  color: var(--accent);
}
.combo-control {
  position: relative;
  display: flex;
  align-items: center;
  width: 100%;
  min-width: 0;
}
.combo-input {
  width: 100%;
  padding-right: 52px;
  text-overflow: ellipsis;
}
.combo-adornments {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  display: inline-flex;
  align-items: center;
  gap: 2px;
  user-select: none;
}
.combo-clear,
.combo-arrow {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 24px;
  border-radius: 5px;
  color: var(--muted);
  cursor: pointer;
  line-height: 1;
}
.combo-clear {
  font-size: 16px;
}
.combo-arrow {
  font-size: 12px;
  transition: transform 0.14s ease;
}
.combo-arrow.open {
  transform: rotate(180deg);
}
.combo-clear:hover,
.combo-arrow:hover {
  color: var(--ink);
  background: color-mix(in srgb, var(--line) 45%, transparent);
}
.combo-menu {
  position: absolute;
  left: 0;
  right: 0;
  top: calc(100% + 4px);
  z-index: 60;
  max-height: 260px;
  overflow-y: auto;
  overflow-x: hidden;
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 9px;
  padding: 4px;
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.28);
  box-sizing: border-box;
}
.combo-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 10px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13.5px;
  line-height: 1.4;
  color: var(--ink);
  overflow-wrap: anywhere;
}
.combo-option.active {
  background: color-mix(in srgb, var(--accent) 16%, transparent);
}
.combo-option.selected {
  color: var(--accent);
  font-weight: 600;
}
.combo-label {
  min-width: 0;
  flex: 1;
  overflow-wrap: anywhere;
}
.combo-meta {
  display: block;
  margin-top: 2px;
  color: var(--muted);
  font-weight: 400;
  font-size: 12px;
}
.combo-check {
  flex: none;
  color: var(--accent);
}
.combo-mark {
  background: color-mix(in srgb, var(--accent) 28%, transparent);
  color: inherit;
  border-radius: 3px;
  padding: 0 1px;
}
.combo-empty {
  padding: 8px 10px;
  font-size: 12.5px;
  color: var(--muted);
}
.combo-custom {
  border-top: 1px solid var(--line);
  margin-top: 3px;
  padding-top: 8px;
  color: var(--accent);
}
</style>
