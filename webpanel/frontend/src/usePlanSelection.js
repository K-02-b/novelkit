import { computed, ref, watch } from 'vue'
import { matchingPlans } from './planning.js'

export function usePlanSelection(records, pageSize = ref(20)) {
  const status = ref('pending')
  const query = ref('')
  const offset = ref(0)
  const open = ref(false)
  const selected = ref(new Set())
  const filtered = computed(() => matchingPlans(records.value, status.value, query.value))
  const page = computed(() => filtered.value.slice(offset.value, offset.value + pageSize.value))
  const pending = computed(() => filtered.value.filter((row) => row.status === 'pending'))
  const onPage = computed(() => page.value.filter((row) => row.status === 'pending'))
  const checked = computed(() => onPage.value.filter((row) => selected.value.has(row.id)).length)
  const ids = computed(() =>
    pending.value.filter((row) => selected.value.has(row.id)).map((row) => row.id),
  )

  // Keep cross-page choices only while the filters and book snapshot are unchanged.
  watch([records, status, query, open, pageSize], () => {
    selected.value = new Set()
  })
  watch([status, query, pageSize], () => (offset.value = 0))
  watch(records, () => {
    if (offset.value >= filtered.value.length)
      offset.value = Math.floor(Math.max(0, filtered.value.length - 1) / pageSize.value) * pageSize.value
  })

  function togglePage(value) {
    for (const { id } of onPage.value) {
      if (value) selected.value.add(id)
      else selected.value.delete(id)
    }
  }

  function toggleAll() {
    selected.value = new Set(
      ids.value.length === pending.value.length ? [] : pending.value.map((i) => i.id),
    )
  }

  return {
    status,
    query,
    offset,
    pageSize,
    open,
    selected,
    filtered,
    page,
    pending,
    onPage,
    checked,
    ids,
    togglePage,
    toggleAll,
  }
}
