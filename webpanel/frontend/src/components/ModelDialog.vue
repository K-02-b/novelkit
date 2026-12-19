<script setup>
import { ref, nextTick, onBeforeUnmount } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { X } from '@lucide/vue'
import { notify, request } from '../api'
import ModelForm from './ModelForm.vue'
const modal = ref(null)
const form = ref(null)
const open = ref(false)
async function ensure(credentials) {
  const status = credentials ?? (await request('/api/settings/credentials'))
  if (status.all_set) return true
  open.value = true
  await nextTick()
  modal.value?.showModal()
  return false
}
function allow() {
  return form.value?.allow() ?? true
}
function close(saved = false) {
  if (!saved && !allow()) return
  modal.value.close()
  open.value = false
  if (saved) notify('已保存模型配置。请再次点击要执行的操作。')
}
onBeforeRouteLeave(allow)
onBeforeRouteUpdate(allow)
onBeforeUnmount(() => modal.value?.close())
defineExpose({ ensure })
</script>
<template>
  <dialog ref="modal" v-if="open" aria-labelledby="model-title" @cancel.prevent="close()">
    <div class="section stack">
      <div class="row between tight">
        <h2 id="model-title">先配置模型，再使用 AI</h2>
        <button class="ghost icon" aria-label="关闭模型配置" @click="close()"><X /></button>
      </div>
      <p class="quiet">可使用订阅或 API 服务。保存后会回到当前页面，保留你的选择，不会自动调用模型。</p>
      <ModelForm ref="form" embedded @saved="close(true)" />
    </div>
  </dialog>
</template>
