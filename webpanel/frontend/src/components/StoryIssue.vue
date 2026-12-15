<script setup>
import { computed, ref } from 'vue'
import { duplicateDrafts } from '../story'
import StoryRecord from './StoryRecord.vue'

const props = defineProps({ issue: Object, byId: Map, busy: Boolean })
const emit = defineEmits(['change', 'edit', 'jump'])
const open = ref(false)
const limit = ref(10)
const group = computed(() => props.issue.ids.map((id) => props.byId.get(id)))
const entries = computed(() =>
  group.value.slice(0, limit.value).map((item) => ({
    item,
    others:
      props.issue.kind === 'duplicate' && group.value.length <= 500
        ? duplicateDrafts(group.value, item)
        : [],
  })),
)
</script>

<template>
  <details class="entry" @toggle="open = $event.target.open">
    <summary>{{ issue.message }}</summary>
    <div class="stack tight" v-if="open">
      <StoryRecord
        v-for="{ item, others } of entries"
        :key="item.id"
        :item="item"
        :busy="busy"
        @change="(action, ids) => emit('change', action, ids)"
        @edit="$emit('edit', $event)"
        @jump="$emit('jump', $event)"
      >
        <template #review>
          <button
            v-if="others.length"
            class="small"
            :disabled="busy"
            @click="emit('change', 'reject', others)"
          >
            保留此条，忽略 {{ others.length }} 条相同草稿
          </button>
        </template>
      </StoryRecord>
      <button v-if="group.length > limit" class="small" @click="limit += 10">
        还有 {{ group.length - limit }} 条相关记录
      </button>
    </div>
  </details>
</template>
