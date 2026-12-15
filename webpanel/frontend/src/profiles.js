// Keep the service order. A custom deployment ID need not appear in /models.
export function modelList(input, current = '') {
  const lines = [current, ...input.split('\n')]
  return [...new Set(lines.map((s) => s.trim()).filter(Boolean))]
}

export function mergeDiscovered(input, current, discovered) {
  const saved = modelList(input, current)
  const known = new Set(saved)
  let added = 0
  for (const id of discovered) {
    if (known.size >= 500) break
    if (typeof id !== 'string' || /[\r\n\0]/.test(id) || id.length > 256) continue
    if (!id.trim() || known.has(id.trim())) continue
    known.add(id.trim())
    added++
  }
  return { added, list: [...known].join('\n') }
}
