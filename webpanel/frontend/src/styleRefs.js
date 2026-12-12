export function splitTags(value) {
  return uniqueTags(value.split(/[,，、;；\n]/))
}
export function sourceName(kind) {
  return kind === 'translation' ? '已有译文' : '英文原作'
}
export function chapterLabel(book, n) {
  return book?.chapters?.find((c) => c.num === n)?.title || '第 ' + n + ' 章'
}
export function mergePins(pins, next) {
  const distinct = new Map()
  for (const p of [...pins, ...next]) distinct.set(p.book + '/' + p.num, p)
  return [...distinct.values()]
}

export function uniqueTags(tags) {
  const distinct = new Map()
  for (const raw of tags) {
    const tag = raw.normalize('NFKC').trim().replace(/\s+/g, ' ')
    if (tag && !distinct.has(tag.toLowerCase())) distinct.set(tag.toLowerCase(), tag)
  }
  return [...distinct.values()]
}
export function hasTag(tags, label) {
  const target = label.normalize('NFKC').toLowerCase()
  return tags.some((t) => t.normalize('NFKC').toLowerCase() === target)
}

export function preparePolicy(settings, pins = [], genres = []) {
  return {
    ...settings,
    pins: mergePins(settings.pins, pins),
    enabled: settings.enabled || pins.length > 0 || genres.length > 0,
    auto: settings.auto || genres.length > 0,
    tags: uniqueTags([...settings.tags, ...genres]),
  }
}
