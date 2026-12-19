import { bookRoute } from './book.js'

// Keep one round trip in this tab. No queries, selected IDs or manuscript
// text are written to browser history, local storage or the evidence URL.
let visit
export function inspectStory(router, work, point, reader) {
  const { number, paragraph, row, side, storyState } = point
  const target = {
    ...bookRoute(work, 'reader', number),
    query: { inspect: 'story', paragraph, row, side },
  }
  if (storyState.view === 'proofread') target.query.revision = point.version
  const origin = router.currentRoute.value.fullPath
  const source = router.resolve(target).fullPath
  const position = history.state.position
  if (source === origin) return false
  visit = { origin, source, position, storyState, reader }
  router.push(target)
  return true
}

// Both the explicit return button and the browser's Back land on the
// original history entry. Visiting an unrelated chapter must not reopen it.
export function storyVisit(router) {
  if (!visit) return {}
  const path = router.currentRoute.value.fullPath
  const position = history.state.position
  if (position === visit.position + 1 && path === visit.source) {
    if (visit.storyState.view === 'proofread') return { returnLabel: '返回全书校对' }
    if (visit.storyState.view === 'cards') return { returnLabel: '返回本书记忆' }
    return { returnLabel: visit.storyState.planState ? '返回翻译规划' : '返回剧情记忆' }
  }
  const previous = visit
  visit = null
  return position === previous.position && path === previous.origin ? previous : {}
}

// Keep the record in the same visual slot, including inside the scrollable
// chapter dialog. A reviewed record may disappear; its neighbour takes over.
export function storyAnchor(panel, id) {
  const frame = panel.closest('.continuity-body') || document.scrollingElement
  const top = frame === document.scrollingElement ? 0 : frame.getBoundingClientRect().top
  const rows = [...panel.querySelectorAll('[data-story-id]')]
  const index = rows.findIndex((row) =>
    id ? row.dataset.storyId === id : row.getBoundingClientRect().bottom > top + 80,
  )
  const row = rows[index]
  if (!row) return { scroll: frame.scrollTop }
  return {
    id: row.dataset.storyId,
    neighbour: (rows[index + 1] || rows[index - 1])?.dataset.storyId,
    y: row.getBoundingClientRect().top - top,
    scroll: frame.scrollTop,
  }
}

export function restoreStoryAnchor(panel, anchor) {
  if (!panel || !anchor) return
  const frame = panel.closest('.continuity-body') || document.scrollingElement
  const rows = [...panel.querySelectorAll('[data-story-id]')]
  const row =
    rows.find((r) => r.dataset.storyId === anchor.id) ||
    rows.find((r) => r.dataset.storyId === anchor.neighbour)
  if (!row) {
    frame.scrollTop = anchor.scroll
    return
  }
  const top = frame === document.scrollingElement ? 0 : frame.getBoundingClientRect().top
  frame.scrollTop += row.getBoundingClientRect().top - top - anchor.y
}
