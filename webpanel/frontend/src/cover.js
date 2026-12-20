export const summaryRetries = '回复无效时，每步最多自动重试 2 次。兼容性重试另计，重试可能额外收费。'

export function summaryProgress({ calls, completed = 0 }) {
  if (completed) return `已自动保存 ${completed}/${calls} 步，预计还需请求 ${calls - completed} 次。`
  return `预计请求 ${calls} 次。` + (calls > 1 ? '每步自动保存，中断后可继续。' : '')
}

export function summaryTransfer(plan) {
  return plan?.completed
    ? `从第 ${plan.completed + 1} 步继续，发送剩余原文或阶段摘要。`
    : '将向所选服务发送全部原文。'
}

export function summaryConsent(work, plan) {
  const { chapters, chars, chunks, calls, completed = 0 } = plan
  return [
    `《${work}》共 ${chapters} 章（${chars.toLocaleString()} 字），分 ${chunks} 批。`,
    summaryProgress(plan) + (!completed && calls > 1 ? '本书只保留最近一次进度。' : ''),
    summaryTransfer(plan) + '成功后会替换现有总结和美术描述。',
    summaryRetries,
  ].join('\n')
}

export function inputCount(references, source) {
  const ids = new Set(references.map((a) => a.id))
  if (source) ids.add(source.id)
  return ids.size
}

// A cover stores resolved models with the manuscript. In this browser keep
// following the default only while the saved selection still matches it.
// A distinct choice saved by another client always takes precedence.
export function coverModelKey(choice) {
  return choice?.profile_id && choice.model
    ? JSON.stringify([choice.profile_id, choice.model, choice.mode ?? ''])
    : ''
}

export function followsCoverDefault(saved, marker, kind, suggested, current) {
  if (saved?.profile_id) return !!marker && marker === coverModelKey(saved)
  // Keep the existing image recommendation on a new book when it differs
  // from the active text model.
  return kind === 'summary' || coverModelKey(suggested) === coverModelKey(current)
}
