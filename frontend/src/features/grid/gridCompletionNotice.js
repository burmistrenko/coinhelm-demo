export function completionNoticeKey(accountId, run) {
  const trigger = run?.protection_trigger;
  const closedAt = trigger?.closedAtMs ?? run?.short_cycle_closed_at;
  return accountId && run?.id && trigger?.reason && closedAt != null
    ? `coinhelm:grid-completion:${accountId}:${run.id}:${closedAt}:${trigger.reason}` : null;
}

export function completionNoticeDismissed(storage, key) {
  try { return Boolean(key && storage.getItem(key) === 'dismissed'); } catch { return false; }
}

export function dismissCompletionNotice(storage, key) {
  try { if (key) storage.setItem(key, 'dismissed'); } catch { /* This session can still close the notice. */ }
}
