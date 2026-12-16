import { inspectEndpoint, modelList } from './profiles.js'

export function coverGroups(credentials) {
  return credentials.profiles
    .filter((group) => group.configured)
    .map((group) => ({
      ...group,
      models: modelList(group.models.join('\n'), group.model || credentials.keys.API_MODEL.default),
      recipient:
        inspectEndpoint(group.base_url, group.protocol, credentials.keys.API_BASE_URL?.default)
          .normalized || group.base_url,
    }))
}

export function initialChoice(groups, active, saved, kind) {
  const image = kind === 'image'
  if (saved?.profile_id) return { ...saved, ...(image && { mode: saved.mode || 'auto' }) }
  const current = groups.find((group) => group.id === active)
  const preferred =
    image &&
    groups.find((group) => group.models.some((id) => group.capabilities?.[id]?.image_output === true))
  const group = preferred || current || groups[0]
  const model = preferred && group.models.find((id) => group.capabilities?.[id]?.image_output === true)
  return {
    profile_id: group?.id || '',
    model: model || group?.model || group?.models[0] || '',
    ...(image && { mode: 'auto' }),
  }
}

export function modelStatus(group, choice, kind, hasImages) {
  if (!group)
    return { error: choice.profile_id ? '配置组已移除，请重新选择。' : '请先在设置中保存配置组。' }
  if (!group.models.includes(choice.model)) return { error: '请选择该组中已保存的模型。' }
  const cap = group.capabilities?.[choice.model] || {}
  if (kind === 'summary') {
    if (cap.text_input === false) return { error: '该模型不支持文本输入，请换用文字模型。' }
    if (cap.text_output === false) return { error: '该模型不支持文本输出，请换用文字模型。' }
    return { unknown: cap.text_input == null || cap.text_output == null }
  }
  if (group.protocol === 'anthropic_messages')
    return { error: 'Anthropic Messages 不支持生图，请换用其他配置组。' }
  const tool =
    choice.mode === 'responses' || (choice.mode === 'auto' && group.protocol === 'openai_responses')
  if (!tool && cap.image_output === false)
    return { error: '该模型不支持直接生成图片。请更换模型，或在高级设置中选择支持的生图工具。' }
  if (hasImages && cap.image_input === false)
    return { error: '该模型不支持图片输入。请更换模型，或移除参考图后仅用文字生成。' }
  return { unknown: tool || cap.image_output == null || (hasImages && cap.image_input == null) }
}
