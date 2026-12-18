import { chapterRange } from './story.js'

export const reviewModes = {
  manual: '人工审核',
  smart: '智能审核',
  full: '全自动审核',
  organize: '全书记忆整理',
}
export const reviewAccess =
  '审核范围只限定草稿。审核模型可检索本书任意章节的原文，含后文，并接收命中片段。'
export const reviewPolicies = {
  organize:
    'AI 按主题核对全书已确认记忆，合并重复出处，保留原文引句和修改历史。待审核草稿和已有译文不变。',
  smart: 'AI 可确认有明确依据的概括，忽略琐事，合并重复出处。别名、状态变化和冲突留给人工。',
  full: 'AI 按主题查证上下文和历史版本，合并重复出处并复核冲突。可修正草稿、更新、补充、标记失效或将不同事实分开保留。误判风险较高。',
}
export const reviewDecisions = {
  approve: 'AI 通过',
  reject: 'AI 忽略',
  merge: 'AI 合并',
  correct: 'AI 修正',
  separate: 'AI 独立保留',
  update: 'AI 更新',
  append: 'AI 补充',
  archive: 'AI 标记失效',
  pending: '需人工',
}

const outcomes = {
  approved: '通过',
  rejected: '忽略',
  merged: '合并',
  corrected: '修正',
  separated: '独立保留',
  updated: '更新',
  appended: '补充',
  archived: '标记失效',
}

export function reviewSummary(batch) {
  const handled = batch.count - batch.pending
  // Retain unresolved work even if rounding would show 100% for a long book.
  const tenths = batch.count ? Math.round((handled * 1000) / batch.count) : 0
  let rate = batch.count ? `${tenths / 10}%` : '—'
  if (handled > 0 && tenths === 0) rate = '<0.1%'
  if (batch.pending > 0 && tenths === 1000) rate = '>99.9%'
  const details = Object.entries(outcomes)
    .filter(([field]) => batch[field] > 0)
    .map(([field, label]) => `${label} ${batch[field]}`)
  return { handled, rate, details }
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

export function reviewBudget(plan) {
  const n = plan.memory_chars
  return Number.isSafeInteger(n) && n > 0 ? `每批查证最多返回 ${n.toLocaleString('zh-CN')} 个字符。` : ''
}

export function reviewConsent(plan, group) {
  if (plan.mode === 'organize') {
    return [
      `将 ${plan.groups} 个主题的已确认记忆、原文引句及补充证据发送给「${group.name}」的 ${plan.model}（${group.recipient}）。`,
      '包含人工确认的记录。合并可能影响后续翻译，可在整理记录中整批撤销。不会重新提取或修改已保存的译文。',
      `最多 ${plan.max_calls} 次请求，可能产生费用。`,
    ].join('\n')
  }
  return [
    `${reviewModes[plan.mode]}会将草稿、原文片段和相关记忆发送给「${group.name}」的 ${plan.model}（${group.recipient}）。`,
    reviewPolicies[plan.mode],
    reviewAccess + reviewBudget(plan),
    '可对照前文待审线索。经后文证实的事实仅从证实章起用于翻译。',
    `含查证和重试最多 ${plan.max_calls} 次审核请求，可能产生费用。审核通过的记忆可用于翻译，无法核实的记录留给人工。`,
  ].join('\n')
}

export function hasAnalysisWork(plan) {
  return (
    plan?.calls > 0 ||
    plan?.resume_drafts > 0 ||
    (plan?.recheck?.pending > 0 && plan.recheck.max_calls > 0)
  )
}

export function validRecheckBudget(value) {
  return Number.isInteger(value) && value >= 1 && value <= 100
}

export function matchesRecheck(budget, choice, plan) {
  // Older servers have no recheck preview. They can still run ordinary analysis.
  if (!plan) return budget === 0
  if (plan.budget !== budget || plan.max_calls !== budget) return false
  return budget === 0 || (validRecheckBudget(budget) && plan.model === choice.model)
}

export function analysisConsent(work, plan, analysis, review) {
  const lines = []
  if (plan.calls) {
    const summary = `《${work}》的 ${plan.chapters} 章中文原文，共 ${plan.characters.toLocaleString()} 字`
    const recipient = `「${analysis.name}」的 ${plan.model}（${analysis.recipient}）`
    lines.push(
      `将${summary}发送给${recipient}。分析模型可按需查阅本书前文的相关记忆、待审线索和原文引句。基础请求 ${plan.calls} 次，含工具及兼容重试最多 ${plan.max_attempts} 次，可能产生费用。`,
    )
  }
  if (plan.resume_drafts)
    lines.push(
      `继续审核《${work}》中 ${plan.resume_chapters} 章的 ${plan.resume_drafts} 条未审草稿，无需重新提取。`,
    )
  if (plan.review?.max_calls) lines.push(reviewConsent(plan.review, review))
  else if (plan.calls) lines.push('结果需审核后才能用于翻译。')
  if (plan.recheck?.max_calls) {
    const { model, max_calls, pending } = plan.recheck
    lines.push(
      `增量复核将《${work}》受影响章节的相关原文片段、本章记忆和前文证据发送给「${analysis.name}」的 ${model}（${analysis.recipient}）。`,
      `所选范围内当前待复核 ${pending} 章。任务还会检查运行期间新增的受影响章节，额外最多 ${max_calls} 次复核请求，可能产生费用。新建议只保存为待审草稿，不改动原有记忆和译文。`,
    )
  }
  return lines.join('\n')
}
