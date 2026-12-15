<script setup>
import { ref, reactive, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ExternalLink } from '@lucide/vue'
import { post, notify, workspace, report } from '../api'
import ModelForm from '../components/ModelForm.vue'
const model = ref(null)
const tools = reactive({})
const toolPending = ref('')
onBeforeRouteLeave(() => model.value?.allow() ?? true)
watch(
  () => workspace.tools,
  (list) => {
    for (const tool of list) if (!(tool.id in tools)) tools[tool.id] = tool.url
  },
  { immediate: true },
)
async function saveTool(id) {
  toolPending.value = id
  try {
    const result = await post('/api/tools', { id, url: tools[id] })
    workspace.tools = result.tools
    tools[id] = result.tools.find((t) => t.id === id).url
    notify('工具地址已保存')
  } catch (e) {
    report(e)
  } finally {
    toolPending.value = ''
  }
}
</script>
<template>
  <div class="narrow">
    <div class="title-row">
      <p class="eyebrow">PREFERENCES</p>
      <h1>设置</h1>
    </div>
    <ModelForm ref="model" />
    <details v-if="workspace.tools.length" class="card section">
      <summary>外部工具</summary>
      <div class="stack">
        <p class="muted">可选的第三方服务需要单独部署。请只处理你拥有版权或已获授权的作品。</p>
        <form
          class="stack tight"
          v-for="tool in workspace.tools"
          :key="tool.id"
          @submit.prevent="saveTool(tool.id)"
        >
          <label :for="tool.id"
            >{{ tool.label }} <small>{{ tool.reachable ? '可连接' : '未连接' }}</small></label
          >
          <div class="row wrap">
            <input
              class="flex"
              type="url"
              :id="tool.id"
              :disabled="!!toolPending"
              v-model.trim="tools[tool.id]"
              placeholder="留空恢复默认地址"
            />
            <button :disabled="!!toolPending">保存</button>
            <a
              class="button icon"
              :aria-label="'打开' + tool.label"
              :href="workspace.health.tool_proxy ? '/tools/' + tool.id + '/' : tool.url"
              target="_blank"
              rel="noopener noreferrer"
              ><ExternalLink
            /></a>
          </div>
        </form>
      </div>
    </details>
  </div>
</template>
