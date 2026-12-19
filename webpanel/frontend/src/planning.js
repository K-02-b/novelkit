import { matchesStatus } from './reviewFilter.js'
import { chapterTitle } from './book.js'
import { usageNotice } from './taskModels.js'
import { matchesReview, reviewModes, reviewOptions } from './storyReview.js'

export const planningNames = { character: '人物全局分析', term: '术语审定' }

export function names(text) {
  return [
    ...new Set(
      text
        .split(/[、，,\n]/)
        .map((item) => item.trim())
        .filter(Boolean),
    ),
  ]
}

export function planningOptions(kind, choice, revision, targets, force, mode = 'manual', reviewer) {
  return {
    kind,
    profile_id: choice.profile_id,
    profile_version: revision,
    model: choice.model,
    targets: names(targets),
    force,
    ...reviewOptions(mode, reviewer),
  }
}

export function matchesEstimate(options, estimate) {
  const { review } = options
  if (!matchesPlanningBudget(options, estimate) || estimate.audit !== false) return false
  if (!matchesReview(review?.mode ?? 'manual', review, estimate.review)) return false
  if (!review) return true
  const limit = estimate.review.max_calls
  return estimate.calls ? limit > 0 && limit <= estimate.max_calls - estimate.calls : limit === 0
}

function matchesPlanningBudget(options, estimate) {
  return (
    estimate?.kind === options.kind &&
    estimate.model === options.model &&
    !!estimate.version &&
    Number.isSafeInteger(estimate.calls) &&
    estimate.calls >= 0 &&
    Number.isSafeInteger(estimate.max_calls) &&
    estimate.max_calls >= estimate.calls
  )
}

export function planningBudget(plan) {
  return `含查证、${plan.review ? '审核、' : ''}重试在内，合计最多 ${plan.max_calls} 次请求。`
}

export function planningConsent(work, plan, group, reviewer) {
  const term = plan.kind === 'term'
  const sources =
    '相关人物卡、已确认记忆、待审线索、原文片段' + (term ? '及相关术语库译名和冲突记录' : '')
  return [
    `《${work}》· ${planningNames[plan.kind]}`,
    `将${sources}发送给「${group.name}」的 ${plan.model}（${group.recipient}）。允许模型按需查阅本书任意章节和相关记忆。`,
    `基础规划请求 ${plan.calls} 次。` + usageNotice(group),
    ...(plan.review
      ? [
          `${reviewModes[plan.review.mode]}仅处理本次新增的规划。`,
          ...reviewDisclosure(plan.review, reviewer),
          `审核最多 ${plan.review.max_calls} 次请求。` + usageNotice(reviewer),
        ]
      : ['结果仅保存为待审核规划。']),
    planningBudget(plan),
    term ? '确认后按章使用译名，不改写原术语库或已译正文。' : '确认后供翻译使用，不改写已译正文。',
  ].join('\n')
}

export function newRule(start = 1, term = false) {
  if (term) return { start, end: null, translation: '', instruction: '' }
  return {
    start,
    end: null,
    start_paragraph: null,
    end_paragraph: null,
    viewpoint: '',
    scene: '',
    instruction: '',
  }
}

export function nextRule(last) {
  const term = 'translation' in last
  if (last.end == null || last.end === '') return newRule(last.start, term)
  return last.end_paragraph
    ? { ...newRule(last.end), start_paragraph: last.end_paragraph + 1 }
    : newRule(last.end + 1, term)
}

function endpoint(chapter, paragraph) {
  return chapterTitle(chapter) + (paragraph ? `第 ${paragraph} 段` : '')
}

export function ruleRange(rule) {
  const begin = endpoint(rule.start, rule.start_paragraph)
  if (rule.end == null) return begin + '起'
  if (rule.start === rule.end && !rule.start_paragraph && !rule.end_paragraph) return begin
  return begin + ' 至 ' + endpoint(rule.end, rule.end_paragraph)
}

// Never forward server-owned IDs, review states, audit history or digests as editable fields.
export function editPlan(item) {
  const term = item.kind === 'term'
  const fields = term
    ? {
        context: item.context || '',
        alternatives: (item.alternatives || []).map(({ translation, reason }) => ({
          translation,
          reason,
        })),
      }
    : {
        aliases: (item.aliases || []).join('、'),
        attribute: item.attribute || '',
      }
  return {
    entity: item.entity || '',
    ...fields,
    truth: item.truth || '',
    established_from: item.established_from ?? 1,
    revealed_at: item.revealed_at ?? 1,
    reason: item.reason || '',
    rules: item.rules?.map((rule) => {
      const editable = newRule(1, term)
      for (const key of Object.keys(editable)) editable[key] = rule[key] ?? editable[key]
      return editable
    }) || [newRule(1, term)],
    evidence: (item.evidence || []).map(({ chapter, paragraph, quote }) => ({
      chapter,
      paragraph,
      quote,
    })),
  }
}

function optional(number) {
  return number === '' || number == null ? null : number
}

export function planValues(form) {
  const term = 'context' in form
  return {
    ...form,
    ...(term ? { attribute: form.context || '固定译名' } : { aliases: names(form.aliases) }),
    rules: form.rules.map((rule) => ({
      ...rule,
      end: optional(rule.end),
      ...(!term && {
        start_paragraph: optional(rule.start_paragraph),
        end_paragraph: optional(rule.end) == null ? null : optional(rule.end_paragraph),
      }),
    })),
  }
}

export function matchingPlans(rows, status, query) {
  const text = query.trim().toLowerCase()
  return rows.filter((row) => {
    if (!matchesStatus(row, status)) return false
    return (
      !text ||
      [
        row.entity,
        ...(row.aliases || []),
        row.attribute,
        row.context,
        row.truth,
        ...row.rules.flatMap((rule) => [rule.instruction, rule.translation]),
        ...(row.alternatives || []).map((candidate) => candidate.translation),
      ]
        .join(' ')
        .toLowerCase()
        .includes(text)
    )
  })
}

export function planReviewOptions(kind, mode, ids, version, profileVersion, choice, resume) {
  return {
    kind,
    mode,
    ids,
    plan_version: version,
    ...(resume && { resume }),
    profile_version: profileVersion,
    profile_id: choice.profile_id,
    model: choice.model,
  }
}

export function matchesPlanReview(options, plan) {
  return (
    matchesPlanningBudget(options, plan) &&
    plan.mode === options.mode &&
    (plan.resume ?? null) === (options.resume ?? null) &&
    plan.total === options.ids.length &&
    Number.isSafeInteger(plan.skipped) &&
    plan.skipped >= 0 &&
    plan.skipped <= plan.total &&
    (plan.total > plan.skipped ? plan.calls > 0 : plan.calls === 0)
  )
}

export const planReviewDecisions = {
  approve: 'AI 已确认',
  revise: 'AI 已修正并确认',
  reject: 'AI 已忽略',
  pending: '需人工核对',
}

function reviewDisclosure(plan, group) {
  const full = plan.mode === 'full'
  const sources = full
    ? '待审规划、引文、已确认规划、相关人物卡、记忆及术语库资料'
    : '待审规划和原文引句'
  return [
    `将${sources}发送给「${group.name}」的 ${plan.model}（${group.recipient}）。`,
    full
      ? '允许模型按需检索本书任意章节及记忆树，自行判断提前用词和剧透风险。可自动确认、修正规则后确认或忽略。保留人工锁和原文校验，误判风险较高。'
      : '自动确认依据充分、无冲突的规划，疑难项保留待审。',
  ]
}

export function planReviewConsent(work, plan, group) {
  return [
    `《${work}》· ${planningNames[plan.kind]} · ${reviewModes[plan.mode]} ${plan.total - plan.skipped} 条`,
    ...(plan.resume ? ['仅继续本批未处理的规划，已审核或留给人工的条目不再发送。'] : []),
    ...reviewDisclosure(plan, group),
    '通过的规划会用于后续翻译，已译正文不变。',
    `预计 ${plan.calls} 次请求，最多 ${plan.max_calls} 次。` + usageNotice(group),
  ].join('\n')
}

export const planModes = { manual: '手动批量', smart: reviewModes.smart, full: reviewModes.full }
export const planDecisions = {
  approve: '确认',
  revise: '修正后确认',
  reject: '忽略',
  pending: '需人工',
  skipped: '跳过',
}

export function planReviewStats(run) {
  return Object.entries(planDecisions)
    .filter(([key]) => run.counts[key] > 0)
    .map(([key, label]) => `${label} ${run.counts[key]} 条`)
    .join(' · ')
}

export function resumableReview(run) {
  return (
    !!run &&
    !run.undone &&
    ['smart', 'full'].includes(run.mode) &&
    Array.isArray(run.remaining) &&
    run.remaining.length > 0 &&
    run.processed < run.total
  )
}
