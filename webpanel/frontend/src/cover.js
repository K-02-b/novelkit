import { inspectEndpoint, modelList, protocolInfo } from './profiles.js'

export function coverGroups(credentials) {
  return credentials.profiles
    .filter((group) => group.configured)
    .map((group) => {
      const info = protocolInfo(group.protocol)
      const model = group.model || info.subscription?.defaultModel || credentials.keys.API_MODEL.default
      return {
        ...group,
        models: modelList(group.models.join('\n'), model),
        recipient: info.subscription
          ? info.label
          : inspectEndpoint(group.base_url, group.protocol, credentials.keys.API_BASE_URL?.default)
              .normalized || group.base_url,
      }
    })
}

export function usageNotice(group) {
  return protocolInfo(group?.protocol).subscription ? '本次调用会消耗订阅额度。' : '服务方可能收取费用。'
}

export function inputCount(references, source) {
  const ids = new Set(references.map((a) => a.id))
  if (source) ids.add(source.id)
  return ids.size
}

export function initialChoice(groups, active, saved, kind) {
  const image = kind === 'image'
  if (saved?.profile_id) {
    const group = groups.find((g) => g.id === saved.profile_id)
    const subscription = protocolInfo(group?.protocol).subscription
    return { ...saved, ...(image && { mode: subscription ? 'auto' : saved.mode || 'auto' }) }
  }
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

export function modelStatus(group, choice, kind, imageCount = 0) {
  if (!group)
    return { error: choice.profile_id ? '配置组已移除，请重新选择。' : '请先在设置中保存配置组。' }
  if (!group.models.includes(choice.model)) return { error: '请选择该组中已保存的模型。' }
  const subscription = protocolInfo(group.protocol).subscription
  if (subscription) {
    const limit = subscription.maxReferences
    if (kind === 'image' && imageCount > limit)
      return {
        error:
          '参考图和修改底图合计最多 ' +
          limit +
          ' 张，当前有 ' +
          imageCount +
          ' 张。请在封面设计中移除多余的参考图，或更换配置组。',
      }
    return {}
  }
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
  if (imageCount && cap.image_input === false)
    return { error: '该模型不支持图片输入。请更换模型，或移除参考图后仅用文字生成。' }
  return { unknown: tool || cap.image_output == null || (imageCount > 0 && cap.image_input == null) }
}
