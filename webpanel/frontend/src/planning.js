import { chapterTitle } from './book.js'
import { usageNotice } from './taskModels.js'

export const planningNames = { character: '人物全局分析' }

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

export function planningOptions(kind, choice, revision, targets, force, audit) {
  return {
    kind,
    profile_id: choice.profile_id,
    profile_version: revision,
    model: choice.model,
    targets: names(targets),
    force,
    audit,
  }
}

export function matchesEstimate(options, estimate) {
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

export function planningConsent(work, plan, group, audit) {
  return [
    `《${work}》· ${planningNames[plan.kind]}`,
    `将相关人物卡、已确认记忆、待审线索和原文片段发送给「${group.name}」的 ${plan.model}（${group.recipient}）。允许模型按需查阅本书任意章节和相关记忆。`,
    `基础请求 ${plan.calls} 次，含查证、复核及重试最多 ${plan.max_calls} 次。` + usageNotice(group),
    audit
      ? '允许同一模型复核新建议，自动确认有依据且无冲突的规划。疑难项仍交给人工。'
      : '结果仅保存为待审核规划。',
    '确认后供翻译使用，不改写已译正文。',
  ].join('\n')
}

export function newRule(start = 1) {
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
  if (last.end == null || last.end === '') return newRule(last.start)
  return last.end_paragraph
    ? { ...newRule(last.end), start_paragraph: last.end_paragraph + 1 }
    : newRule(last.end + 1)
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
  return {
    entity: item.entity || '',
    aliases: (item.aliases || []).join('、'),
    attribute: item.attribute || '',
    truth: item.truth || '',
    established_from: item.established_from ?? 1,
    revealed_at: item.revealed_at ?? 1,
    reason: item.reason || '',
    rules: item.rules?.map(
      ({ start, end, start_paragraph, end_paragraph, viewpoint, scene, instruction }) => ({
        ...newRule(),
        start,
        end,
        start_paragraph,
        end_paragraph,
        viewpoint,
        scene,
        instruction,
      }),
    ) || [newRule()],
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
  return {
    ...form,
    aliases: names(form.aliases),
    rules: form.rules.map((rule) => ({
      ...rule,
      end: optional(rule.end),
      start_paragraph: optional(rule.start_paragraph),
      end_paragraph: optional(rule.end) == null ? null : optional(rule.end_paragraph),
    })),
  }
}

export function matchingPlans(rows, status, query) {
  const text = query.trim().toLowerCase()
  return rows.filter((row) => {
    if (status && row.status !== status) return false
    return (
      !text ||
      [
        row.entity,
        ...(row.aliases || []),
        row.attribute,
        row.truth,
        ...row.rules.map((rule) => rule.instruction),
      ]
        .join(' ')
        .toLowerCase()
        .includes(text)
    )
  })
}
