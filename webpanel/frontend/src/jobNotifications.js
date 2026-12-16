// The live stream owns the current task's state. An older history response
// must never turn a finished task back into a running one.
export function recentTasks(current, recent) {
  if (!current) return []
  return [current, ...recent.filter((item) => item.id !== current.id)].slice(0, 10)
}

export function readTaskIds(saved, lastRead, entries) {
  const ids = new Set(saved.split(',').filter(Boolean))
  // Older versions only kept the last result seen. Preserve that boundary
  // without treating a newer result as read, even while the panel is open.
  if (!saved && lastRead) {
    const index = entries.findIndex((item) => item.id === lastRead)
    if (index >= 0)
      for (const item of entries.slice(index)) if (item.state !== 'running') ids.add(item.id)
  }
  return ids
}

export function markResultsRead(read, items) {
  const ids = new Set(read)
  for (const item of items) {
    if (item.state !== 'running') ids.add(item.id)
  }
  // Match the worker's in-memory history limit. Store only opaque task IDs.
  return [...ids].slice(-40).join(',')
}
