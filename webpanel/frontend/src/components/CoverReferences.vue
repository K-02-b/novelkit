<script setup>
import { ref } from 'vue'
import { CloudUpload, X } from '@lucide/vue'
defineProps({ images: Array, selectedId: String, disabled: Boolean })
const emit = defineEmits(['upload', 'remove'])
const types = [
  { kind: 'genre', title: '同品类封面', copy: '只参考构图、配色与版式。' },
  { kind: 'content', title: '同内容原图', copy: '参考人物与场景，也可直接选作封面。' },
]
const target = ref('')
function choose(kind, event) {
  const files = Array.from(event.target.files)
  event.target.value = ''
  if (files.length) emit('upload', kind, files)
}
function drop(kind, event) {
  target.value = ''
  if (event.dataTransfer.files?.length) emit('upload', kind, Array.from(event.dataTransfer.files))
}
</script>
<template>
  <div class="cover-refs section card stack">
    <div class="stack tight">
      <div class="row between">
        <h2>参考图</h2>
        <small>{{ images.length }} / 6</small>
      </div>
      <small>可选，支持 JPG、PNG、WebP，每张不超过 10 MiB。请使用有权提交的图片。</small>
    </div>
    <div v-for="type of types" :key="type.kind" class="stack tight group">
      <strong>{{ type.title }}</strong>
      <small>{{ type.copy }}</small>
      <div v-if="images.some((i) => i.kind === type.kind)" class="previews">
        <div v-for="asset of images.filter((i) => i.kind === type.kind)" :key="asset.id" class="preview">
          <a :href="asset.url" target="_blank" rel="noopener" :title="asset.name">
            <img :alt="asset.name" :src="asset.url + '?thumb=1'" />
          </a>
          <button
            v-if="asset.id !== selectedId"
            class="icon"
            :aria-label="'删除参考图 ' + asset.name"
            :disabled="disabled"
            @click="emit('remove', asset)"
          >
            <X />
          </button>
          <small v-else>正式封面</small>
        </div>
      </div>
      <label
        v-if="images.length < 6"
        class="row uploader"
        :class="{ dragging: target === type.kind }"
        @dragover.prevent="target = type.kind"
        @dragleave="target = ''"
        @drop.prevent="drop(type.kind, $event)"
      >
        <CloudUpload /> 上传{{ type.title }}
        <input
          type="file"
          class="sr-only"
          :aria-label="'上传' + type.title"
          multiple
          accept="image/png,image/jpeg,image/webp"
          :disabled="disabled"
          @change="choose(type.kind, $event)"
        />
      </label>
    </div>
    <small>上传时只保存到工作区，生成或修改封面时会将两类参考图一并发送。</small>
  </div>
</template>
<style scoped>
.cover-refs {
  align-self: start;
}
.group {
  border-top: 1px solid var(--line);
  padding-top: 16px;
}
.uploader {
  position: relative;
  justify-content: center;
  gap: 7px;
  cursor: pointer;
  border: 1px dashed var(--strong);
  border-radius: 9px;
  background: var(--field);
  padding: 13px 8px;
  color: var(--text);
}
.uploader:hover,
.uploader:focus-within,
.uploader.dragging {
  background: var(--active);
  border-color: var(--accent);
  color: var(--accent);
}
.uploader :deep(svg) {
  color: var(--accent);
}
.uploader input[type='file'] {
  width: 1px;
  min-height: 1px;
  padding: 0;
  border: 0;
}
.previews {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(85px, 1fr));
  gap: 10px;
  margin: 6px 0;
}
.preview {
  aspect-ratio: 3/4;
  position: relative;
  border-radius: 8px;
  background: var(--field);
  overflow: hidden;
}
.preview img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  position: absolute;
}
.preview button.icon {
  position: absolute;
  right: 3px;
  top: 3px;
  width: 28px;
  min-height: 28px;
  height: 28px;
  color: white;
  background: #0d191dcc;
  border: none;
}
.preview small {
  position: absolute;
  bottom: 0;
  left: 0;
  right: 0;
  color: white;
  background: #0d191dcc;
  text-align: center;
  padding: 3px;
}
</style>
