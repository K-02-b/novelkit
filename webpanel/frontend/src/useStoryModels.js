import { computed, reactive, ref, shallowRef } from 'vue'
import { request, post, useLoader } from './api.js'
import { analysisChoice, rememberAnalysis } from './book.js'
import { initialChoice, modelStatus, taskGroups } from './taskModels.js'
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
    const choice = ref({})
    const group = computed(() => groups.value.find((g) => g.id === choice.value.profile_id))
    return reactive({
      choice,
      group,
      error: computed(() => modelStatus(group.value, choice.value, kind).error),
      select(value) {
        choice.value = value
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
        for (const kind of kinds) {
          const saved = analysisChoice(work, kind)
          selections[kind].choice = initialChoice(groups.value, data.active_id, saved, kind)
        }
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
