export function splitTags(value) {
  const distinct = new Map()
  for (const raw of value.split(/[,，、;；\n]/)) {
    const tag = raw.normalize('NFKC').trim().replace(/\s+/g, ' ')
    if (tag && !distinct.has(tag.toLowerCase())) distinct.set(tag.toLowerCase(), tag)
  }
  return [...distinct.values()]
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
