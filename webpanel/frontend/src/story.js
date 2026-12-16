export function chapterRange(scope, current, start, end) {
  if (scope === 'all') return {}
  if (scope === 'current') return { start: current, end: current }
  if (![start, end].every((n) => Number.isInteger(n) && n >= 0 && n <= 999999999) || end < start)
    return null
  return { start, end }
}

export function analysisCost(estimate, input, output) {
  if (!estimate || ![input, output].every((n) => Number.isFinite(n) && n >= 0)) return null
  return (estimate.input_tokens * input + estimate.output_tokens * output) / 1e6
}

export function paragraphRow(rows, paragraph, side) {
  if (!Number.isInteger(paragraph) || paragraph < 1) return null
  const field = side === 'en' ? 'en_parts' : 'zh_parts'
  let seen = 0
  for (const [index, row] of rows.entries()) {
    seen += row[field].length
    if (seen >= paragraph) return index + 1
  }
  return null
}

export const kindLabels = {
  identity: '身份',
  relationship: '关系',
  alias: '别名',
  event: '事件',
  setting: '设定',
  voice: '口吻',
  preference: '翻译偏好',
}

export function isEdge(item) {
  return item.kind === 'relationship' || item.kind === 'alias'
}

// Match novelkit.story._visible: choose the latest state before testing freshness.
export function visibleAt(items, chapter, viewpoint) {
  if (!Number.isInteger(chapter) || chapter < 0) return []
  const states = new Map()
  const shown = []
  const valid = (i) => i.until == null || i.until >= chapter
  const normalize = (i) => i.value.trim().replace(/\s+/g, ' ').replace(/。+$/, '')
  for (const item of items) {
    if (
      item.status !== 'approved' ||
      item.revealed > chapter ||
      (item.known_by.length && !item.known_by.includes(viewpoint)) ||
      (viewpoint && item.known_from != null && item.known_from > chapter)
    )
      continue
    if (['identity', 'setting', 'relationship', 'voice'].includes(item.kind)) {
      const key = JSON.stringify([item.kind, item.subject, item.object])
      const group = states.get(key)
      if (!group || group[0].revealed < item.revealed) states.set(key, [item])
      else if (group[0].revealed === item.revealed) group.push(item)
    } else if (!item.stale && valid(item)) shown.push(item)
  }
  for (const group of states.values()) {
    const latest = group.filter(valid)
    if (latest.length && !latest.at(-1).stale && new Set(latest.map(normalize)).size === 1) {
      shown.push(latest.at(-1))
    }
  }
  return shown
}

// The audit groups overlapping evidence. Keep shorter, later or private
// versions for explicit review instead of silently changing their scope.
export function duplicateDrafts(group, keep) {
  if (!group.includes(keep) || keep.stale || keep.status === 'rejected') return []
  return group
    .filter(
      (i) =>
        i.id !== keep.id &&
        i.status === 'pending' &&
        !i.stale &&
        i.revealed === keep.revealed &&
        i.until === keep.until &&
        i.known_from === keep.known_from &&
        i.kind === keep.kind &&
        i.subject === keep.subject &&
        i.object === keep.object &&
        i.value === keep.value &&
        i.known_by.length === keep.known_by.length &&
        i.known_by.every((name) => keep.known_by.includes(name)),
    )
    .map((i) => i.id)
}

export function connections(items) {
  const graph = new Map()
  function add(name, neighbor, outgoing, item) {
    if (!graph.has(name)) graph.set(name, [])
    graph.get(name).push({ neighbor, outgoing, item })
  }
  for (const item of items) {
    if (!isEdge(item)) continue
    add(item.subject, item.object, true, item)
    add(item.object, item.subject, false, item)
  }
  return graph
}

// Keep references to facts, never clone a second copy of their source text.
export function filterTree(tree, byId, query, status) {
  const key = query.trim().toLowerCase()
  if (!key && !status) return tree
  const match = (value) =>
    String(value ?? '')
      .toLowerCase()
      .includes(key)
  const entries = []
  for (const entry of tree) {
    const branches = []
    let count = 0
    let pending = 0
    const name = match(entry.name)
    for (const branch of entry.branches) {
      const nodes = []
      const category = name || match(kindLabels[branch.kind])
      for (const node of branch.nodes) {
        const title = category || match(node.title)
        const ids = node.ids.filter((id) => {
          const item = byId.get(id)
          if (!item || (status && item.status !== status)) return false
          if (!title && ![item.subject, item.object, item.value, item.quote, item.chapter].some(match))
            return false
          count++
          if (item.status === 'pending') pending++
          return true
        })
        if (ids.length) nodes.push({ ...node, ids })
      }
      if (nodes.length) branches.push({ ...branch, nodes })
    }
    if (branches.length) entries.push({ ...entry, count, pending, branches })
  }
  return entries
}
