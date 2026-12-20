<script setup>
import { computed, ref } from 'vue'
import { Download, Check, Image, WandSparkles } from '@lucide/vue'
import TaskModel from './TaskModel.vue'
import { inputCount } from '../cover'
import { modelStatus, usageNotice } from '../taskModels'

const props = defineProps({
  items: Array,
  groups: Array,
  references: Array,
  selectedId: String,
  busy: Boolean,
  locked: Boolean,
  refreshingId: String,
  following: Boolean,
})
const emit = defineEmits(['select', 'revise', 'design', 'refresh', 'default'])
const current = defineModel('current', { type: String, required: true })
const choice = defineModel('choice', { type: Object, required: true })
const notes = defineModel('notes', { type: Object, required: true })
const candidate = computed(() => props.items.find((a) => a.id === current.value))
const originals = computed(() =>
  props.items.filter((a) => a.kind === 'content' && a.id !== current.value),
)
const history = computed(() => props.items.filter((a) => a.kind === 'generated'))
const compare = ref('')
const original = computed(
  () => originals.value.find((a) => a.id === compare.value) || originals.value[0],
)
const group = computed(() => props.groups.find((g) => g.id === choice.value.profile_id))
const count = computed(() => inputCount(props.references, candidate.value))
const status = computed(() => modelStatus(group.value, choice.value, 'image', count.value))
const base = computed(() => props.items.find((a) => a.id === candidate.value?.source_id))
function name(asset) {
  if (asset.kind === 'content') return '原图 · ' + asset.name
  return '第 ' + (history.value.indexOf(asset) + 1) + ' 版 · ' + (asset.model || asset.name)
}
</script>

<template>
  <section v-if="candidate" class="cover-deck card section stack">
    <div class="row wrap between tight">
      <h2>选用与修改</h2>
      <small>生成 {{ history.length }} 版 · 原图 {{ items.length - history.length }} 张</small>
    </div>
    <div class="cover-pair" :class="{ single: !original }">
      <figure>
        <label
          >查看封面
          <select v-model="current" aria-label="查看封面" :disabled="locked">
            <option v-for="entry in items" :key="entry.id" :value="entry.id">
              {{ name(entry) }}{{ selectedId === entry.id ? '（正式）' : '' }}
            </option>
          </select>
        </label>
        <a :href="candidate.url" target="_blank" rel="noopener" class="sheet">
          <img :src="candidate.url" alt="候选封面" />
        </a>
        <figcaption>
          {{ candidate.width }} × {{ candidate.height }}
          <span v-if="current === selectedId" class="chosen accent"><Check />正式封面</span>
          <button v-else class="primary" :disabled="locked" @click="emit('select', candidate)">
            设为正式封面
          </button>
        </figcaption>
      </figure>
      <figure v-if="original">
        <label
          >对比原图
          <select :value="original.id" aria-label="对比原图" @change="compare = $event.target.value">
            <option v-for="entry in originals" :key="entry.id" :value="entry.id">
              {{ entry.name }}
            </option>
          </select>
        </label>
        <a :href="original.url" target="_blank" rel="noopener" class="sheet">
          <img :src="original.url" alt="对比原图" />
        </a>
        <figcaption>
          {{ original.width }} × {{ original.height }}
          <span v-if="original.id === selectedId" class="chosen accent"><Check />正式封面</span>
          <button v-else :disabled="locked" @click="emit('select', original)">选用这张原图</button>
        </figcaption>
      </figure>
    </div>
    <p v-if="candidate.instruction" class="caption">
      {{ base ? '基于' + name(base) + ' · ' : '' }}{{ candidate.instruction }}
    </p>
    <div class="row wrap between tight">
      <a :href="candidate.url + '?download=1'" download class="text-link"><Download />下载封面</a>
      <small>{{ original ? '下载左侧候选封面。' : '' }}点击图片可查看原尺寸。</small>
    </div>
    <details v-if="history.length > 1" class="revision">
      <summary>生成历史 · {{ history.length }} 版</summary>
      <div class="versions">
        <label v-for="(asset, index) of history" :key="asset.id" :title="name(asset)">
          <input
            class="sr-only"
            type="radio"
            name="cover-version"
            :value="asset.id"
            v-model="current"
            :disabled="locked"
          />
          <img :src="asset.url + '?thumb=1'" loading="lazy" alt="" />
          <small>第 {{ index + 1 }} 版{{ asset.id === selectedId ? ' · 正式' : '' }}</small>
        </label>
      </div>
    </details>
    <details :key="current" class="revision">
      <summary>在此图上修改</summary>
      <div class="stack">
        <small
          >以「{{
            name(candidate)
          }}」为底图，连同总结、美术描述和所有参考图一起发送。新图单独保存。</small
        >
        <TaskModel
          v-model="choice"
          :following="following"
          @default="emit('default', $event)"
          kind="image"
          :groups="groups"
          :image-count="count"
          :disabled="busy"
          :refreshing-id="refreshingId"
          @refresh="emit('refresh', $event)"
        />
        <label
          >修改要求
          <textarea
            v-model="notes[current]"
            aria-label="修改要求"
            maxlength="3000"
            rows="4"
            :disabled="locked"
            placeholder="例如，保留图中的人物和船，改成日落时分，给书名多留一些空间。"
          />
        </label>
        <div class="row wrap between tight">
          <small>{{ usageNotice(group) }}</small>
          <button
            class="primary"
            :disabled="busy || !!status.error || !notes[current]?.trim()"
            @click="emit('revise', candidate)"
          >
            <WandSparkles />生成修改版
          </button>
        </div>
      </div>
    </details>
  </section>
  <section v-else class="card empty">
    <Image :size="30" />
    <h2>还没有候选封面</h2>
    <p>在封面设计中上传同内容原图，或从文字生成一张新图。</p>
    <button class="primary" @click="emit('design')">去设计封面</button>
  </section>
</template>

<style scoped>
.cover-deck {
  width: 100%;
  max-width: 930px;
  margin: auto;
  gap: 13px;
}
.cover-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: clamp(10px, 2.5vw, 25px);
}
.cover-pair.single {
  grid-template-columns: minmax(0, 460px);
  justify-content: center;
}
figure {
  margin: 0;
  display: grid;
  gap: 10px;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr);
}
figure label,
figure select {
  min-width: 0;
  width: 100%;
  text-overflow: ellipsis;
}
figure .sheet {
  display: grid;
  place-items: center;
  grid-template: minmax(0, 1fr) / minmax(0, 1fr);
  border-radius: 10px;
  background: var(--field);
  height: clamp(150px, min(52svh, 47vw), 600px);
  padding: clamp(5px, 1.3vw, 18px);
  cursor: zoom-in;
}
.sheet img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  min-width: 0;
  min-height: 0;
}
figcaption,
.caption {
  font-size: 13px;
  color: var(--muted);
}
figcaption {
  display: grid;
  justify-items: center;
  gap: 6px;
}
figcaption button,
.chosen {
  max-width: 100%;
  padding-inline: clamp(4px, 1.4vw, 18px);
  font-size: 14px;
}
.chosen {
  display: flex;
  align-items: center;
  gap: 4px;
  min-height: 38px;
}
.versions {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(104px, 1fr));
  gap: 10px;
}
.versions label {
  position: relative;
  align-items: center;
  padding: 6px;
  border-radius: 10px;
  border: 1px solid var(--line);
  cursor: pointer;
}
.versions label:has(:checked) {
  border-color: var(--accent);
  background: var(--active);
}
.versions label:focus-within {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.versions img {
  width: 100%;
  aspect-ratio: 2/3;
  object-fit: contain;
  border-radius: 6px;
}
.caption {
  padding: 10px;
  background: var(--field);
  white-space: pre-wrap;
  max-height: 130px;
  overflow: auto;
}
.revision {
  border-top: 1px solid var(--line);
  padding-top: 12px;
}
.revision summary {
  padding: 5px 0;
}
@media (max-width: 640px) {
  figcaption button {
    font-size: 13px;
  }
  .cover-deck {
    padding: 14px;
  }
  .cover-pair.single .sheet {
    height: min(90vw, 50svh);
  }
  .cover-pair:not(.single) .sheet {
    height: 55vw;
  }
  .cover-pair select {
    padding-inline: 5px;
  }
  figcaption {
    font-size: 12px;
  }
}
</style>
