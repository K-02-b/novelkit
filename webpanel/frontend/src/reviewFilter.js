export function matchesStatus(item, status) {
  if (status === 'manual') return item.status === 'pending' && item.review?.decision === 'pending'
  return !status || item.status === status
}
