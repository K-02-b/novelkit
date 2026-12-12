function escapePattern(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function sideMatcher(entries, english = false) {
  const map = new Map()
  for (const [word, term] of entries) {
    const key = english ? word.toLowerCase() : word
    if (key && !map.has(key)) map.set(key, term)
  }
  if (!map.size) return null
  const alternatives = Array.from(map.keys())
    .sort((a, b) => b.length - a.length)
    .map(escapePattern)
  const pattern = alternatives.join('|')
  const re = new RegExp(
    english ? `(?<![a-z0-9])(?:${pattern})(?![a-z0-9])` : pattern,
    english ? 'gi' : 'g',
  )
  return { re, lookup: (s) => map.get(english ? s.toLowerCase() : s) }
}

export function termMatcher(entries, rows) {
  const text = rows
    .flatMap((r) => r.en_parts)
    .join('\n')
    .toLowerCase()
  const terms = entries.map((entry, i) => {
    const words = (entry.translations || [entry.translation]).filter(Boolean)
    // Presence is independent of longest-match rendering and of the search query.
    const missing = !words.some((word) =>
      new RegExp(`(?<![a-z0-9])${escapePattern(word)}(?![a-z0-9])`, 'i').test(text),
    )
    return { ...entry, words, missing, hue: Math.round((i * 137.508 + 158) % 360) }
  })
  return {
    zh: sideMatcher(terms.map((t) => [t.term, t])),
    en: sideMatcher(
      terms.flatMap((t) => t.words.map((w) => [w, t])),
      true,
    ),
    missing: terms.filter((t) => t.missing),
  }
}

function split(text, re, map) {
  if (!re) return [{ text }]
  const parts = []
  let pos = 0
  for (const m of text.matchAll(re)) {
    if (m.index > pos) parts.push({ text: text.slice(pos, m.index) })
    parts.push({ text: m[0], ...map(m[0]) })
    pos = m.index + m[0].length
  }
  if (pos < text.length) parts.push({ text: text.slice(pos) })
  return parts
}

// Return text nodes, never markup. Search takes precedence over term highlights.
export function tokenize(text, query, side) {
  const search = query ? new RegExp(escapePattern(query), 'ig') : null
  return split(text, search, () => ({ hit: true })).flatMap((part) => {
    if (part.hit || !side) return [part]
    return split(part.text, side.re, (s) => ({ term: side.lookup(s) }))
  })
}

export function cleanSelection(text) {
  return text
    .split('\n')
    .map((s) => s.trim())
    .filter(Boolean)
    .join('\n')
}
export function englishText(rows) {
  return rows
    .flatMap((r) => r.en_parts)
    .map((p) => p.trim())
    .filter(Boolean)
    .join('\n\n')
}
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    return
  } catch {
    /* Support HTTP servers without the Clipboard API. */
  }
  const node = document.createElement('textarea')
  node.value = text
  node.style.cssText = 'position:fixed;top:0;opacity:0'
  document.body.append(node)
  try {
    node.select()
    if (!document.execCommand('copy')) throw new Error('剪贴板不可用，请手动选择译文复制')
  } finally {
    node.remove()
  }
}
