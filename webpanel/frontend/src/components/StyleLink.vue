<script setup>
import { computed, ref, watch } from 'vue'
import { NotebookPen } from '@lucide/vue'
import { request, useLoader, workPath } from '../api'
const props = defineProps({ work: String, chapter: Object })
const { load, error, busy } = useLoader()
const preview = ref(null)
const path = workPath(props.work, '/style')
watch(
  () => props.chapter,
  (chapter) => {
    preview.value = null
    load(
      async (signal) => {
        const { settings } = await request(path, { signal })
        if (!settings.enabled) return null
        if (!chapter.has_origin) return { matches: [], warnings: ['缺少原文'] }
        return request(path + '/preview', {
          method: 'POST',
          signal,
          body: { chapter: chapter.num, settings },
        })
      },
      (data) => {
        preview.value = data
      },
    )
  },
  { immediate: true },
)
const detail = computed(() => {
  if (busy.value) return '…'
  if (error.value) return '读取失败'
  if (!preview.value) return '未启用'
  const matches = preview.value.matches
  if (!matches.length) return '无匹配'
  const content = matches.some((m) => m.excerpt)
    ? '含片段'
    : matches.some((m) => m.guide)
      ? '含说明'
      : '仅统计'
  return matches.length + ' 章 · ' + content
})
const title = computed(() => {
  if (!preview.value) return error.value || '为这部作品选择文风参考'
  return (
    [
      ...preview.value.matches.map((m) => m.reason + ' · ' + m.title + ' / ' + m.chapter),
      ...preview.value.warnings,
    ].join('\n') || '当前章节没有匹配的参考'
  )
})
</script>
<template>
  <RouterLink
    class="button small ghost style-link"
    aria-label="文风参考"
    :title="title"
    :to="{ name: 'styles', query: { work, chapter: chapter.num } }"
  >
    <NotebookPen />文风参考
    <span :class="{ accent: preview?.matches.length, warn: error || preview?.warnings.length }">{{
      detail
    }}</span>
  </RouterLink>
</template>
