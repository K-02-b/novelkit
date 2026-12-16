// Keep the service order. A custom deployment ID need not appear in /models.
export const PROTOCOLS = [
  {
    id: 'openai_chat',
    label: 'OpenAI 兼容（Chat Completions，推荐）',
    hint: '填写服务商提供的 OpenAI 兼容地址（如 https://.../compatible-mode/v1 或 https://api.deepseek.com/v1），不要填裸域名 API Host。',
    placeholder: 'https://api.deepseek.com',
  },
  {
    id: 'openai_responses',
    label: 'OpenAI Responses API',
    hint: '使用新版 /responses 接口与 /models 列表接口，适用于 OpenAI 及兼容 Responses 协议的网关。',
    placeholder: 'https://api.openai.com/v1',
  },
  {
    id: 'anthropic_messages',
    label: 'Anthropic Messages',
    hint: '使用 x-api-key 请求头与 /v1/messages（及 /v1/models），填写如 https://api.anthropic.com。',
    placeholder: 'https://api.anthropic.com',
  },
  {
    id: 'dashscope',
    label: '阿里云 DashScope / MaaS',
    hint: '支持填 compatible-mode/v1、/api/v1 或阿里云域名，自动规范化到对应的兼容接口端点。',
    placeholder: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
  },
  {
    id: 'agy',
    label: 'agy 订阅（Antigravity CLI）',
    subscription: {
      login: 'agy login',
      defaultModel: 'gemini-4-hydrogen-low',
      maxReferences: 3,
    },
  },
  {
    id: 'codex',
    label: 'Codex 订阅（ChatGPT 登录）',
    hint: '请用官方 Codex CLI 登录 ChatGPT。可用模型和图片权限取决于账号，额外用量按账号设置结算。',
    subscription: {
      login: 'codex login',
      defaultModel: 'gpt-5.4',
      maxReferences: 7,
    },
  },
]

export function protocolInfo(id) {
  return PROTOCOLS.find((p) => p.id === id) || PROTOCOLS[0]
}

// A subscription uses the panel user's CLI session and its own model catalog.
export function protocolChange(previous, protocol) {
  const next = protocolInfo(protocol).subscription
  if (previous === protocol || (!next && !protocolInfo(previous).subscription)) return { protocol }
  return { protocol, base_url: '', api_key: '', model: next?.defaultModel || '', models: '' }
}

export function connectionFields({ protocol, base_url, api_key }) {
  if (protocolInfo(protocol).subscription) return { protocol }
  return { protocol, base_url, api_key: api_key.trim() }
}

export function inspectEndpoint(
  rawUrl,
  protocol = 'openai_chat',
  defaultUrl = 'https://api.deepseek.com',
) {
  const info = protocolInfo(protocol)
  if (info.subscription) {
    return {
      valid: true,
      normalized: '',
      chatUrl: '',
      modelsUrl: '',
      warning: '',
      suggestion: '',
      suggestedProtocol: '',
    }
  }
  const proto = info.id
  const trimmed = String(rawUrl || '').trim()
  const fallback =
    proto === 'openai_chat' ? defaultUrl || PROTOCOLS[0].placeholder : protocolInfo(proto).placeholder
  const candidate = trimmed || fallback
  const missingScheme = Boolean(trimmed) && !/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(trimmed)
  const parseTarget = missingScheme ? 'https://' + candidate : candidate

  let parsed
  try {
    parsed = new URL(parseTarget)
  } catch {
    return {
      valid: false,
      normalized: '',
      chatUrl: '',
      modelsUrl: '',
      warning: 'API 地址格式无效，请使用完整的 https://... 地址。',
      suggestion: '',
      suggestedProtocol: '',
    }
  }
  if (
    !['http:', 'https:'].includes(parsed.protocol) ||
    !parsed.hostname ||
    parsed.username ||
    parsed.search ||
    parsed.hash
  ) {
    return {
      valid: false,
      normalized: '',
      chatUrl: '',
      modelsUrl: '',
      warning: '请使用完整的 HTTP(S) 地址，不含凭据、查询参数或片段。',
      suggestion: '',
      suggestedProtocol: '',
    }
  }

  let path = parsed.pathname.replace(/\/+$/, '')
  const lowPath = path.toLowerCase()
  const host = parsed.hostname.toLowerCase()
  const isDashscopeHost = host.includes('dashscope') || host.endsWith('.aliyuncs.com')

  let warning = ''
  let suggestion = ''
  let suggestedProtocol = ''

  if (proto === 'dashscope') {
    path = path.replace(/\/(?:chat\/completions|models|responses)$/i, '')
    if (!path || /^\/api\/v1(?:\/|$)/i.test(path) || /^\/compatible-mode$/i.test(path)) {
      path = '/compatible-mode/v1'
    }
    const normalized = `${parsed.origin}${path}`
    if (missingScheme) {
      warning = '检测到缺少 https:// 协议头，建议一键补全为标准阿里云兼容地址。'
      suggestion = normalized
    } else if (/^\/api\/v1(?:\/|$)/i.test(lowPath) || !lowPath) {
      warning =
        '已按阿里云 DashScope 规则自动映射到 OpenAI 兼容端点（/compatible-mode/v1），也可点击下方按钮直接写回输入框。'
      suggestion = normalized
    }
    return {
      valid: !missingScheme,
      normalized,
      chatUrl: `${normalized}/chat/completions`,
      modelsUrl: `${normalized}/models`,
      warning,
      suggestion,
      suggestedProtocol,
    }
  }

  if (proto === 'openai_chat') {
    const stripped = path.replace(/\/(?:chat\/completions|models)$/i, '')
    const base = `${parsed.origin}${stripped}`
    if (missingScheme) {
      const targetPath =
        isDashscopeHost && (!stripped || /^\/api\/v1(?:\/|$)/i.test(stripped))
          ? '/compatible-mode/v1'
          : stripped || '/v1'
      warning = '请填写完整的 https:// 地址，不要只填裸域名 API Host。'
      suggestion = `${parsed.origin}${targetPath}`
      if (isDashscopeHost) suggestedProtocol = 'dashscope'
    } else if (isDashscopeHost && (!stripped || /^\/api\/v1(?:\/|$)/i.test(stripped))) {
      warning =
        '检测到阿里云 DashScope 原生地址或裸 Host：OpenAI 兼容模式应选择 compatible-mode/v1（或切换协议为「阿里云 DashScope / MaaS」）。'
      suggestion = `${parsed.origin}/compatible-mode/v1`
      suggestedProtocol = 'dashscope'
    } else if (/\/(?:chat\/completions|models)$/i.test(path)) {
      warning = 'API 地址只需填到路径前缀（如 .../v1），无需包含 /chat/completions 或 /models。'
      suggestion = base
    }
    return {
      valid: !missingScheme,
      normalized: base,
      chatUrl: `${base}/chat/completions`,
      modelsUrl: `${base}/models`,
      warning,
      suggestion,
      suggestedProtocol,
    }
  }

  if (proto === 'openai_responses') {
    const stripped = path.replace(/\/(?:responses|models)$/i, '')
    const base = `${parsed.origin}${stripped}`
    if (missingScheme) {
      warning = '请补全 https:// 协议头。'
      suggestion = `${parsed.origin}${stripped || '/v1'}`
    } else if (/\/(?:responses|models)$/i.test(path)) {
      warning = 'API 地址只需填到前缀（如 .../v1），无需包含 /responses 或 /models。'
      suggestion = base
    }
    return {
      valid: !missingScheme,
      normalized: base,
      chatUrl: `${base}/responses`,
      modelsUrl: `${base}/models`,
      warning,
      suggestion,
      suggestedProtocol,
    }
  }

  // anthropic_messages
  let stripped = path.replace(/\/(?:messages|models)$/i, '')
  if (!stripped) stripped = '/v1'
  const base = `${parsed.origin}${stripped}`
  if (missingScheme) {
    warning = '请补全 https:// 协议头。'
    suggestion = parsed.origin
  } else if (/\/(?:messages|models)$/i.test(path)) {
    warning = 'Anthropic 地址只需填到域名或 /v1，无需包含 /messages。'
    suggestion = base
  }
  return {
    valid: !missingScheme,
    normalized: base,
    chatUrl: `${base}/messages`,
    modelsUrl: `${base}/models`,
    warning,
    suggestion,
    suggestedProtocol,
  }
}

export function modelList(input, current = '') {
  const lines = [current, ...input.split('\n')]
  return [...new Set(lines.map((s) => s.trim()).filter(Boolean))]
}

export function mergeDiscovered(input, current, discovered) {
  const saved = modelList(input, current)
  const known = new Set(saved)
  let added = 0
  for (const id of discovered) {
    if (known.size >= 500) break
    if (typeof id !== 'string' || /[\r\n\0]/.test(id) || id.length > 256) continue
    if (!id.trim() || known.has(id.trim())) continue
    known.add(id.trim())
    added++
  }
  return { added, list: [...known].join('\n') }
}

// The catalog is stored on the panel host. Never report an unchanged ID list
// as a failed refresh: providers can add image support or change token limits.
export function refreshNotice(result) {
  const { count, added, removed, changed, missing, missing_current, truncated, image_info } = result
  const changes = []
  if (added) changes.push(`新增 ${added} 个`)
  if (removed) changes.push(`移除 ${removed} 个`)
  const summary = changes.length
    ? changes.join('，') + '，已保存。'
    : changed
      ? '已更新并保存模型能力。'
      : '列表与能力没有变化。'
  return [
    `已拉取 ${count} 个模型，` + summary,
    image_info > 0
      ? `其中 ${image_info} 个模型标明了是否支持识图或生图。`
      : '服务未提供识图或生图标记。',
    truncated
      ? '列表可能不完整或已达 500 个上限，未清理旧模型。'
      : missing && `另有 ${missing} 个旧模型本次未列出，已保留。`,
    missing_current && '服务未列出此组的当前模型，已保留原选择。',
  ]
    .filter(Boolean)
    .join('')
}

export function filterModels(options, query = '', { filtering = true } = {}) {
  const list = Array.isArray(options) ? options.filter(Boolean) : []
  const keyword = String(query || '').trim()
  if (!filtering || !keyword) return list
  const low = keyword.toLowerCase()
  return list.filter((item) => item.toLowerCase().includes(low))
}

export function highlightParts(text, query = '') {
  const raw = String(text || '')
  const keyword = String(query || '').trim()
  if (!keyword) return [{ text: raw, match: false }]
  const lowText = raw.toLowerCase()
  const lowKey = keyword.toLowerCase()
  const parts = []
  let start = 0
  while (start < raw.length) {
    const idx = lowText.indexOf(lowKey, start)
    if (idx === -1) {
      parts.push({ text: raw.slice(start), match: false })
      break
    }
    if (idx > start) parts.push({ text: raw.slice(start, idx), match: false })
    parts.push({ text: raw.slice(idx, idx + keyword.length), match: true })
    start = idx + keyword.length
  }
  return parts.length ? parts : [{ text: raw, match: false }]
}

const features = ['image_input', 'image_output', 'text_input', 'text_output']
const limits = ['context_length', 'max_input_tokens', 'max_output_tokens']
const capabilityFields = [...features, ...limits]

// Keep only metadata for IDs in this profile. Missing flags mean unknown and
// must not be treated as false or inferred from a model's name.
export function capabilityRecords(raw, models) {
  const entries = []
  for (const id of models) {
    if (!raw || !Object.hasOwn(raw, id) || !raw[id]) continue
    const row = raw[id]
    const record = {}
    for (const flag of features) record[flag] = typeof row[flag] === 'boolean' ? row[flag] : null
    for (const key of limits) {
      record[key] = Number.isSafeInteger(row[key]) && row[key] > 0 ? row[key] : null
    }
    entries.push([id, record])
  }
  return Object.fromEntries(entries)
}

// An unannotated /models reply shouldn't make an old profile dirty. A missing
// field which used to carry a concrete limit or flag is a meaningful change.
export function capabilitiesChanged(previous, next, models) {
  return models.some((id) =>
    capabilityFields.some((key) => (previous?.[id]?.[key] ?? null) !== (next?.[id]?.[key] ?? null)),
  )
}

function tokens(value, compact) {
  if (!value) return '未知'
  if (compact && value % 1000 === 0) return value / 1000 + 'K'
  return value.toLocaleString('en-US') + (compact ? '' : ' token')
}

export function capabilitySummary(record, compact = false) {
  const cap = record || {}
  if (compact) {
    return [
      cap.image_input == null ? '' : cap.image_input ? '可识图' : '不支持识图',
      cap.image_output == null ? '' : cap.image_output ? '可生图' : '不支持生图',
      cap.context_length && '上下文 ' + tokens(cap.context_length, true),
    ]
      .filter(Boolean)
      .join(' · ')
  }
  if (!capabilityFields.some((key) => cap[key] != null)) {
    return '模型能力未知，暂无服务商提供的说明。'
  }
  const flag = (value) => (value == null ? '未知' : value ? '支持' : '不支持')
  return [
    '图像输入 ' + flag(cap.image_input),
    '图像输出 ' + flag(cap.image_output),
    '上下文 ' + tokens(cap.context_length),
    cap.text_input != null && '文本输入 ' + flag(cap.text_input),
    cap.text_output != null && '文本输出 ' + flag(cap.text_output),
    cap.max_input_tokens && '输入上限 ' + tokens(cap.max_input_tokens),
    cap.max_output_tokens && '输出上限 ' + tokens(cap.max_output_tokens),
  ]
    .filter(Boolean)
    .join(' · ')
}
