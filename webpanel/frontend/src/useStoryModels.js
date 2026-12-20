import { computed, reactive, ref, shallowRef } from 'vue'
import { request, post, useLoader } from './api.js'
import { analysisChoice, rememberAnalysis } from './book.js'
import { defaultChoice, modelStatus, taskGroups } from './taskModels.js'
import { refreshNotice } from './profiles.js'
import { running } from './jobs.js'

// Text tasks share one credentials snapshot but keep distinct model choices.
// The choice never includes a key or consent to run a future review.
export function useStoryModels(work, kinds = ['analysis', 'review']) {
  const { busy, error, load } = useLoader()
  const credentials = shallowRef(null)
  const refreshing = ref('')
  const note = ref('')
  const groups = computed(() => (credentials.value ? taskGroups(credentials.value) : []))
  const locked = computed(() => busy.value || !!refreshing.value || running.value)

  function selection(kind) {
    // Keep a local override separate from the resolved API fields. A manual
    // pick remains pinned even when it currently matches the active model.
    const override = ref(analysisChoice(work, kind))
    const choice = computed(() => override.value || defaultChoice(groups.value, kind))
    const group = computed(() => groups.value.find((g) => g.id === choice.value.profile_id))
    return reactive({
      choice,
      following: computed(() => !override.value),
      group,
      error: computed(() => modelStatus(group.value, choice.value, kind).error),
      select(value) {
        override.value = value
        rememberAnalysis(work, value, kind)
        note.value = error.value = ''
      },
    })
  }
  const selections = Object.fromEntries(kinds.map((kind) => [kind, selection(kind)]))
  function loadProfiles() {
    note.value = ''
    load(
      (signal) => request('/api/settings/credentials', { signal }),
      (data) => {
        credentials.value = data
      },
    )
  }
  async function refreshModels(id) {
    if (locked.value) return
    refreshing.value = id
    error.value = note.value = ''
    try {
      const data = await post('/api/settings/credentials/refresh', {
        id,
        version: credentials.value.version,
      })
      credentials.value = data.status
      note.value = refreshNotice(data)
    } catch (e) {
      error.value = e.message
    } finally {
      refreshing.value = ''
    }
  }
  return {
    ...selections,
    credentials,
    groups,
    locked,
    busy,
    error,
    note,
    load,
    refreshing,
    loadProfiles,
    refreshModels,
  }
}
