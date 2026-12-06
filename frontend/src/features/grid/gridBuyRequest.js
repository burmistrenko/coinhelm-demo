const prefix = 'coinhelm.demo-buy-requests.';
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const buyRequestNotice = 'The BUY response is unconfirmed. Checking the original command; no duplicate command is sent.';
export function readBuyRequests(accountId, storage) {
  try {
    storage ??= window.sessionStorage;
    const saved = JSON.parse(storage.getItem(prefix + accountId));
    if (!saved || typeof saved !== 'object' || Array.isArray(saved)) return {};
    return Object.fromEntries(Object.entries(saved).filter(([symbol, op]) => op?.accountId === accountId &&
      op.symbol === symbol && /^[A-Z0-9]+$/.test(symbol) && uuid.test(op.requestId) && uuid.test(op.runId) &&
      uuid.test(op.cycleGeneration) && Number.isSafeInteger(op.policyRevision) && op.policyRevision >= 0 &&
      typeof op.buyPaused === 'boolean' && typeof op.successText === 'string' &&
      (op.commandId == null || Number.isSafeInteger(op.commandId) && op.commandId > 0)));
  } catch { return {}; }
}
export function saveBuyRequest(op, storage, updateOnly = false) {
  try {
    storage ??= window.sessionStorage;
    const saved = readBuyRequests(op.accountId, storage);
    if (saved[op.symbol] ? saved[op.symbol].requestId !== op.requestId : updateOnly) return false;
    storage.setItem(prefix + op.accountId, JSON.stringify({ ...saved, [op.symbol]: op }));
    return true;
  } catch { return false; }
}
export function clearBuyRequest(op, storage) {
  try {
    storage ??= window.sessionStorage;
    const saved = readBuyRequests(op.accountId, storage);
    if (saved[op.symbol]?.requestId !== op.requestId) return;
    delete saved[op.symbol];
    storage.setItem(prefix + op.accountId, JSON.stringify(saved));
  } catch { /* No recovery storage is permission to resend. */ }
}
