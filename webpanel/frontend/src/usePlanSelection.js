import { computed, ref, watch } from 'vue'
import { matchingPlans } from './planning.js'

// Every edit or review adds one revision, even when two happen in the same second.
// Source evidence and conflicts can also change outside the planning database.
function revision(row) {
  return JSON.stringify([row.history?.length, row.at, row.stale, row.blocked])
}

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

  function selectionSnapshot(rows = pending.value) {
    return rows.filter((row) => selected.value.has(row.id)).map((row) => [row.id, revision(row)])
  }

  function restoreSelection(snapshot) {
    const saved = new Map(snapshot)
    selected.value = new Set(
      pending.value
        .filter((row) => saved.has(row.id) && saved.get(row.id) === revision(row))
        .map((row) => row.id),
    )
  }

  watch([status, query, open], () => {
    selected.value = new Set()
  })
  watch([status, query], () => (offset.value = 0))
  watch(pageSize, (size) => (offset.value = Math.floor(offset.value / size) * size))
  watch(records, (_, previous) => {
    if (selected.value.size) restoreSelection(selectionSnapshot(previous))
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
    selectionSnapshot,
    restoreSelection,
    togglePage,
    toggleAll,
  }
}
