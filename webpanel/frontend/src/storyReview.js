import { chapterRange } from './story.js'

export const reviewModes = { manual: '人工审核', smart: '智能审核', full: '全自动审核' }
export const reviewDecisions = {
  approve: 'AI 通过',
  reject: 'AI 忽略',
  merge: 'AI 合并',
  pending: '需人工',
}

export function reviewOptions(mode, choice) {
  if (mode === 'manual') return {}
  return { review: { mode, profile_id: choice.profile_id, model: choice.model } }
}

// Never offer to start if the preview cannot account for the selected reviewer.
export function matchesReview(mode, choice, plan) {
  if (mode === 'manual') return !plan
  return (
    plan?.mode === mode &&
    plan.model === choice.model &&
    Number.isSafeInteger(plan.max_calls) &&
    plan.max_calls >= 0
  )
}

// Require an explicit change to "all" if a user clears their chapter or record selection.
export function reviewRange(scope, ids, start, end) {
  if (scope === 'all') return {}
  if (scope === 'selected') return ids.length ? { ids: [...ids] } : null
  return scope === 'range' ? chapterRange(scope, null, start, end) : null
}

export function reviewConsent(plan, group) {
  return [
    `${reviewModes[plan.mode]}会将草稿、原文片段和相关记忆发送给「${group.name}」的 ${plan.model}（${group.recipient}）。`,
    `审核最多 ${plan.max_calls} 次请求，可能产生费用。AI 可确认、忽略或合并草稿，确认后可用于翻译。存疑记录留给人工。`,
  ].join('\n')
}
