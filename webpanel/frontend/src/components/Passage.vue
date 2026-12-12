<script setup>
import { computed } from 'vue'
import { tokenize } from '../text'
const props = defineProps({ text: String, query: String, matcher: Object, side: String })
const chunks = computed(() => tokenize(props.text, props.query, props.matcher))
defineEmits(['tip', 'hide'])
</script>
<template>
  <p :lang="side === 'zh' ? 'zh-CN' : 'en'">
    <template v-for="(chunk, i) in chunks" :key="i">
      <mark v-if="chunk.hit">{{ chunk.text }}</mark>
      <span
        v-else-if="chunk.term"
        class="term"
        :class="{ missing: chunk.term.missing }"
        :style="{ '--h': chunk.term.hue }"
        role="button"
        tabindex="0"
        :aria-label="chunk.term.term + ' · ' + chunk.term.translation"
        @pointerenter="$emit('tip', $event, chunk.term)"
        @pointerleave="$emit('hide')"
        @click.stop="$emit('tip', $event, chunk.term, true)"
        @keydown.enter.stop="$emit('tip', $event, chunk.term, true)"
        @keydown.space.prevent.stop="$emit('tip', $event, chunk.term, true)"
        @blur="$emit('hide')"
        >{{ chunk.text }}</span
      >
      <template v-else>{{ chunk.text }}</template>
    </template>
  </p>
</template>
