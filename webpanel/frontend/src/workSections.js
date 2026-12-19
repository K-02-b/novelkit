import { bookRoute } from './book.js'

export const sections = {
  analysis: '逐章分析',
  plan: '翻译规划',
  queue: '审核中心',
  memory: '记忆管理',
}
export const collections = {
  tree: '记忆树',
  cards: '记忆卡与译例',
  timeline: '时间线与关系图',
  audit: '冲突与失效提示',
  organize: '合并重复出处',
  preferences: '校稿偏好',
  proofread: '全书校对',
}
export const queues = { story: '剧情记忆', character: '人物规划', term: '术语规划' }

// Keep old links from the task bell and bookmarks working. An explicit
// destination always takes priority over the last view in this browser.
export function analysisView(query) {
  const plan = ['character', 'term'].includes(query.plan) ? query.plan : ''
  if (plan && (query.planReview || query.section === 'queue')) return ['queue', plan]
  if (plan) return ['plan', plan]
  if (query.review || query.section === 'queue') return ['queue', 'story']
  if (query.organize) return ['memory', 'organize']
  if (typeof query.section === 'string' && Object.hasOwn(collections, query.section))
    return ['memory', query.section]
  return ['analysis', 'analysis']
}

export function analysisRoute(work, section = 'analysis', tab) {
  const route = bookRoute(work, 'analysis')
  if (section === 'plan') route.query = { plan: tab === 'term' ? 'term' : 'character' }
  if (section === 'queue')
    route.query = { section, ...(['character', 'term'].includes(tab) && { plan: tab }) }
  if (section === 'memory') route.query = { section: Object.hasOwn(collections, tab) ? tab : 'tree' }
  return route
}
