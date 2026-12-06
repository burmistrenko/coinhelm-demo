export function gridOperationsForAccount({ items = [], pending = [] }, accountId) {
  return [...items, ...pending].filter((item) => item.accountId === accountId);
}

export function gridOperationsBlocked(state, accountId) {
  return !accountId || !state.ready || Boolean(state.error) || gridOperationsForAccount(state, accountId).length > 0;
}

export function gridOperationNoticeMessage(message = '') {
  return message.replace(/\s*(?:Resubmission|Resending) is blocked\.?$/u, '');
}

// recovery-only access to the user's own pending partial close.
// True only for Demo, a ready/error-free operations state and when EVERY current-account
// entry (items + pending) is a Demo PARTIAL_CLOSE for exactly this symbol. Anything else
// (unknown kind, missing metadata, other symbol, mixed operations) fails closed.
// Identities must be exact non-empty strings without surrounding whitespace; never trimmed
// into validity. Every entry must carry such an accountId, so unscoped entries fail closed.
const isExactIdentity = (value) => typeof value === 'string' && value !== '' && value.trim() === value;

export function gridOwnPartialCloseRecoveryAllowed(state, { accountId, tradingMode, symbol } = {}) {
  if (tradingMode !== 'DEMO' || !isExactIdentity(accountId)) return false;
  if (!isExactIdentity(symbol)) return false;
  if (!state || state.ready !== true || state.error) return false;
  const items = state.items ?? [], pending = state.pending ?? [];
  if (!Array.isArray(items) || !Array.isArray(pending)) return false;
  if ([...items, ...pending].some((item) => !item || typeof item !== 'object'
    || !isExactIdentity(item.accountId))) return false;
  const own = gridOperationsForAccount({ items, pending }, accountId);
  return own.length > 0 && own.every((item) => item.kind === 'PARTIAL_CLOSE'
    && item.symbol === symbol && item.tradingMode === 'DEMO');
}

// Status is polled fast only while an operation is in flight, slowly otherwise, and not at all in a hidden tab.
export const GRID_OPERATIONS_POLL_MS = { busy: 2000, idle: 10000 };
export function gridOperationsPollDelay({ items = [], pending = [] } = {}) {
  return items.length || pending.length ? GRID_OPERATIONS_POLL_MS.busy : GRID_OPERATIONS_POLL_MS.idle;
}
