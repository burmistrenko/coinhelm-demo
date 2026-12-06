// Demo only, ordinary LONG TP/SL = UPDATE_PROTECTION: durable identity of one
// reviewed TP/SL change. It is persisted BEFORE the POST and resolved only through an exact proof
// of the same original request (POST/lookup/seal result echoing requestId, account, run, coin,
// generation, changed values and reviewed current values). A lost response, ANY received error
// status (incl. 401/403/404/409), a timeout or a failed status read is never permission to send the
// change again and never, by itself, proof that it was refused.
// Live never uses this module (legacy behaviour unchanged). No price is computed here.
const PREFIX = 'coinhelm.demo-protection-requests.';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const PRICE = /^\d+(\.\d+)?$/;
const SYMBOL = /^[A-Z0-9]+$/;
const PRICE_KEYS = ['takeProfit', 'stopLoss'];

export const PROTECTION_REQUEST_STORAGE_BLOCKED = 'TP/SL change not sent: the browser did not allow the operation data to be saved. Allow site data storage and review the TP/SL again.';
export const PROTECTION_REQUEST_CONTEXT_BLOCKED = 'TP/SL change not sent: the cycle or the current protection is not confirmed. Review the TP/SL again.';
export const PROTECTION_REQUEST_BUSY = 'The previous TP/SL change is not confirmed yet. A new change will become available after its result.';
export const PROTECTION_REQUEST_UNCERTAIN = 'The send result is not confirmed. Checking whether the TP/SL change was accepted; it is not sent again.';
export const PROTECTION_REQUEST_CHECKING = 'TP/SL change accepted. Waiting for the result; a new change will become available after it.';
export const PROTECTION_REQUEST_NOT_FOUND = 'The server has not found the sent TP/SL change yet. It is not sent again. '
  + 'You can cancel this submission: if the server has not accepted it yet, it will no longer be accepted. '
  + 'Cancelling does not stop a change that was already accepted — its result will then be shown.';
export const PROTECTION_REQUEST_LOOKUP_FAILED = 'Checking the TP/SL change is temporarily unavailable. It is not sent again; checking continues.';
export const PROTECTION_REQUEST_MISMATCH = 'The server returned a different TP/SL change. A new change is blocked; check the position on the exchange.';
export const PROTECTION_REQUEST_UNREADABLE = 'The browser data of the previous TP/SL change cannot be read. A new change is blocked; check the position on the exchange.';
export const PROTECTION_REQUEST_CLEAR_FAILED = 'The result of the previous TP/SL change was received, but the browser did not allow its record to be deleted. '
  + 'A new change is blocked: allow site data storage and reload the page.';
export const PROTECTION_REQUEST_SEALED = 'The TP/SL change send was cancelled: the server had not accepted it, and no exchange actions were performed for it. Review the TP/SL again.';
export const PROTECTION_REQUEST_REFUSED = 'The TP/SL change was not accepted by the server. No exchange actions were performed for it. Review the TP/SL again.';
export const PROTECTION_SEAL_LABEL = 'Cancel send';
// cross-run correction: the uncertainty belongs to the coin on this Demo account; the end of the
// original's Grid session is not proof that the request cannot arrive later, so it never releases the hold.
export const PROTECTION_REQUEST_UNCONFIRMED = 'The exchange result of the TP/SL change is not confirmed: the request may have reached the exchange. It is not sent again. New TP/SL changes and new entries on this coin on this account are blocked until the position is checked on the exchange; stopping and closing remain available.';
export const PROTECTION_REQUEST_UNCONFIRMED_ENDED = 'The exchange result of the previous TP/SL change was never confirmed. Its Grid session has ended, but that does not prove the request will not reach the exchange: new TP/SL changes and new entries on this coin on this account remain blocked. Check the position and orders on the exchange; stopping and closing remain available.';

const RUN_ENDED_STATUSES = ['STOPPED', 'ERROR'];

export const PROTECTION_RECOVERY_TEXT = {
  UNCONFIRMED: PROTECTION_REQUEST_UNCONFIRMED,
  UNCONFIRMED_ENDED: PROTECTION_REQUEST_UNCONFIRMED_ENDED,
  UNCERTAIN: PROTECTION_REQUEST_UNCERTAIN,
  CHECKING: PROTECTION_REQUEST_CHECKING,
  NOT_FOUND: PROTECTION_REQUEST_NOT_FOUND,
  LOOKUP_FAILED: PROTECTION_REQUEST_LOOKUP_FAILED,
  MISMATCH: PROTECTION_REQUEST_MISMATCH,
  UNREADABLE: PROTECTION_REQUEST_UNREADABLE,
  CLEAR_FAILED: PROTECTION_REQUEST_CLEAR_FAILED,
};

const plainObject = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const lower = (value) => String(value ?? '').toLowerCase();

// Exact decimal canonical text without floats or precision limits (same as the server's exact
// protection_price_text): '0.850' === '0.85', '010' === '10', '100' stays '100'. null = not a price.
export function canonicalProtectionPrice(text) {
  if (typeof text !== 'string' || !PRICE.test(text)) return null;
  const [whole, fraction = ''] = text.split('.');
  const integer = whole.replace(/^0+(?=\d)/, '');
  const decimals = fraction.replace(/0+$/, '');
  return decimals ? `${integer}.${decimals}` : integer;
}
// Native current TP/SL: '' and any zero both mean "none" (the quote treats `current || 0` as none).
export function canonicalProtectionCurrent(text) {
  if (text === '') return '';
  const value = canonicalProtectionPrice(text);
  return value === '0' ? '' : value;
}
const canonicalChanges = (changes) => {
  if (!plainObject(changes)) return null;
  const keys = Object.keys(changes).sort();
  if (!keys.length || !keys.every((key) => PRICE_KEYS.includes(key))) return null;
  const out = {};
  for (const key of keys) {
    const value = canonicalProtectionPrice(changes[key]);
    if (value == null) return null;
    out[key] = value;
  }
  return out;
};
const canonicalCurrent = (current) => {
  if (!plainObject(current) || Object.keys(current).length !== PRICE_KEYS.length) return null;
  const out = {};
  for (const key of PRICE_KEYS) {
    const value = canonicalProtectionCurrent(current[key]);
    if (value == null) return null;
    out[key] = value;
  }
  return out;
};
const sameCanonical = (a, b) => a != null && b != null && JSON.stringify(a) === JSON.stringify(b);

const validChanges = (changes) => {
  const canonical = canonicalChanges(changes);
  return Boolean(canonical) && canonical.takeProfit !== '0'; // TP must be > 0 (server model), SL 0 = remove
};
const validCurrent = (current) => canonicalCurrent(current) != null;

export function protectionRequestValid(op) {
  return Boolean(plainObject(op) && typeof op.accountId === 'string' && op.accountId
    && typeof op.symbol === 'string' && SYMBOL.test(op.symbol)
    && typeof op.requestId === 'string' && UUID.test(op.requestId)
    && typeof op.runId === 'string' && UUID.test(op.runId)
    && typeof op.cycleGeneration === 'string' && UUID.test(op.cycleGeneration)
    && validChanges(op.changes) && validCurrent(op.reviewedCurrent)
    && (op.commandId == null || (Number.isSafeInteger(op.commandId) && op.commandId > 0)));
}

// Same original intent: identity, account, run, coin, generation, changed values and reviewed current
// values (decimal-canonical). The command number is NOT part of the intent.
export function sameProtectionIntent(a, b) {
  return Boolean(plainObject(a) && plainObject(b)
    && lower(a.requestId) === lower(b.requestId) && a.requestId
    && lower(a.accountId) === lower(b.accountId) && a.accountId
    && a.symbol === b.symbol
    && lower(a.runId) === lower(b.runId) && a.runId
    && lower(a.cycleGeneration) === lower(b.cycleGeneration) && a.cycleGeneration
    && sameCanonical(canonicalChanges(a.changes), canonicalChanges(b.changes))
    && sameCanonical(canonicalCurrent(a.reviewedCurrent), canonicalCurrent(b.reviewedCurrent)));
}

// `storage` may be a Storage, a function returning one (evaluated inside the try, because a
// browser can throw on access) or omitted (globalThis.localStorage).
const resolveStorage = (storage) => {
  const target = typeof storage === 'function' ? storage() : (storage ?? globalThis.localStorage);
  if (!target || typeof target.getItem !== 'function' || typeof target.setItem !== 'function') throw new Error('storage unavailable');
  return target;
};
// Raw per-account map; other symbols' entries are kept untouched even if this code cannot read them.
const rawAll = (accountId, target) => {
  const raw = target.getItem(PREFIX + accountId);
  if (raw == null) return {};
  const saved = JSON.parse(raw);
  if (!plainObject(saved)) throw new Error('unreadable');
  return saved;
};

// { state: 'NONE' } | { state: 'PENDING', op } | { state: 'UNREADABLE' } | { state: 'UNAVAILABLE' }
export function readProtectionRequest(accountId, symbol, storage) {
  let target;
  try { target = resolveStorage(storage); } catch { return { state: 'UNAVAILABLE', op: null }; }
  try {
    const saved = rawAll(accountId, target);
    if (!(symbol in saved)) return { state: 'NONE', op: null };
    const op = saved[symbol];
    if (protectionRequestValid(op) && op.accountId === accountId && op.symbol === symbol) return { state: 'PENDING', op };
  } catch { /* fall through: something is stored but cannot be read */ }
  return { state: 'UNREADABLE', op: null };
}

// Writes `op` only into an empty slot. Over an existing entry it may ONLY record the command number of
// the exact same original intent (null -> n); the stored intent itself is immutable (its original
// spelling is kept). A newer/other request, changed values/context or a different known command
// number are refused. Verified by reading it back.
export function saveProtectionRequest(op, storage) {
  try {
    if (!protectionRequestValid(op)) return false;
    const target = resolveStorage(storage);
    const all = rawAll(op.accountId, target);
    const existing = all[op.symbol];
    let next = op;
    if (existing !== undefined) {
      if (!protectionRequestValid(existing) || !sameProtectionIntent(existing, op)) return false;
      if (existing.commandId != null && existing.commandId !== op.commandId) return false;
      next = { ...existing, commandId: op.commandId ?? existing.commandId ?? null };
    }
    target.setItem(PREFIX + op.accountId, JSON.stringify({ ...all, [op.symbol]: next }));
    const back = readProtectionRequest(op.accountId, op.symbol, target);
    return back.state === 'PENDING' && JSON.stringify(back.op) === JSON.stringify(next);
  } catch { return false; }
}

// Clears ONLY the matching stored identity; never a newer request. Returns whether it was cleared.
export function clearProtectionRequest(op, storage) {
  try {
    const target = resolveStorage(storage);
    const all = rawAll(op.accountId, target);
    if (all[op.symbol]?.requestId !== op.requestId) return false;
    delete all[op.symbol];
    if (Object.keys(all).length) target.setItem(PREFIX + op.accountId, JSON.stringify(all));
    else target.removeItem(PREFIX + op.accountId);
    return readProtectionStored(op, target) === 'NO';
  } catch { return false; }
}

// Whether this exact identity is still stored: 'YES' | 'NO' | 'UNKNOWN' (storage unreadable).
export function readProtectionStored(op, storage) {
  try {
    const all = rawAll(op.accountId, resolveStorage(storage));
    return all[op.symbol]?.requestId === op.requestId ? 'YES' : 'NO';
  } catch { return 'UNKNOWN'; }
}

// Builds the intent from the exact reviewed quote and pinned context; null = safe block.
export function prepareProtectionRequest({ accountId, symbol, runId, cycleGeneration, quote } = {}, requestId) {
  if (!plainObject(quote?.changes) || !plainObject(quote?.current)) return null;
  const op = {
    accountId: String(accountId ?? ''), symbol: String(symbol ?? ''), requestId: String(requestId ?? ''),
    runId: String(runId ?? ''), cycleGeneration: String(cycleGeneration ?? ''),
    changes: Object.fromEntries(Object.entries(quote.changes)),
    reviewedCurrent: { takeProfit: String(quote.current.takeProfit ?? ''), stopLoss: String(quote.current.stopLoss ?? '') },
    commandId: null,
  };
  return protectionRequestValid(op) ? op : null;
}

export const protectionRequestIdentity = (op) => ({
  requestId: op.requestId, runId: op.runId, cycleGeneration: op.cycleGeneration,
  reviewedCurrent: { ...op.reviewedCurrent },
});
export const protectionRequestPayload = (op) => ({ symbol: op.symbol, ...op.changes });

// No received status is a refusal by itself: an auth retry, a proxy/intermediary answer, 404 while the
// original is still in flight or a 409 after an already accepted original can all follow acceptance.
// Every failed send is therefore resolved through the exact-ID lookup (durable NOT_ACCEPTED/sealed
// proof, the accepted original, or an explicit user seal). Kept as a function for call sites/tests.
export const protectionSubmitUncertain = () => true;

export const protectionRequestMatchesContext = (op, { accountId, symbol, runId, cycleGeneration } = {}) => Boolean(op)
  && op.accountId === String(accountId ?? '') && op.symbol === symbol
  && lower(op.runId) === lower(runId) && lower(op.cycleGeneration) === lower(cycleGeneration);

// Interprets a POST/lookup/seal result for the stored original. Kinds: WAIT, DONE, ERROR (proved never
// sent), UNCONFIRMED (may have reached the exchange; kept), SEALED, REFUSED, MISMATCH. A result proves the original only when it echoes the exact identity AND values;
// missing or different metadata is MISMATCH (blocked), never success.
export function protectionLookupStep(op, result) {
  const mismatch = { kind: 'MISMATCH', op };
  if (!plainObject(op) || !plainObject(result) || result.action !== 'UPDATE_PROTECTION') return mismatch;
  for (const key of ['requestId', 'accountId', 'runId', 'cycleGeneration']) {
    if (typeof result[key] !== 'string' || !result[key] || lower(result[key]) !== lower(op[key])) return mismatch;
  }
  if (result.symbol !== op.symbol
    || !sameCanonical(canonicalChanges(result.changes), canonicalChanges(op.changes))
    || !sameCanonical(canonicalCurrent(result.reviewedCurrent), canonicalCurrent(op.reviewedCurrent))
    || !Number.isSafeInteger(result.commandId) || result.commandId <= 0
    || (op.commandId != null && result.commandId !== op.commandId)) return mismatch;
  const identified = op.commandId == null ? { ...op, commandId: result.commandId } : op;
  const message = typeof result.error === 'string' ? result.error : '';
  if (result.sealed === true) {
    if (result.status !== 'ERROR' || !['SEALED', 'REFUSED'].includes(result.disposition)) return mismatch;
    return { kind: result.disposition, op: identified, message };
  }
  if (result.disposition != null) return mismatch;
  if (result.status === 'PENDING' || result.status === 'PROCESSING') return { kind: 'WAIT', op: identified };
  if (result.status === 'DONE') return { kind: 'DONE', op: identified };
  if (result.status === 'ERROR') {
    // Only the server's explicit durable proof that the native engine was never entered is a safe
    // terminal ERROR. Missing metadata or UNCONFIRMED keeps the original (it may reach the exchange).
    // The hold is persistent: neither protectionHold === false nor a terminal run status releases it
    // (stopping a run is not proof that the request cannot arrive later). `runEnded` only selects the
    // explanation; the original stays stored and blocked until its own DONE / NOT_SENT proof.
    if (result.nativeOutcome === 'NOT_SENT') return { kind: 'ERROR', op: identified, message };
    if (result.nativeOutcome != null && result.nativeOutcome !== 'UNCONFIRMED') return mismatch;
    return { kind: 'UNCONFIRMED', op: identified, message, hold: true,
      runEnded: RUN_ENDED_STATUSES.includes(result.runStatus) };
  }
  return mismatch;
}

export const protectionLookupFailure = (error) => (error?.status === 404 ? 'NOT_FOUND' : 'LOOKUP_FAILED');

// restored-DONE editor seed (UI only; nothing here is sent). Called ONLY for an exact DONE proof of
// the original (protectionLookupStep kind 'DONE') while the SAME account/run/coin/generation is still shown,
// after the awaited refresh. Returns the editable values to seed, or null (invalid original => no seed):
//  - a field changed by the original: the refreshed native value when it canonically equals the proved value,
//    otherwise the exact proved value (SL 0 = removed => '' like a native "no SL"); never the pre-change value;
//  - a field not changed by the original: the refreshed native value;
//  - a field the user explicitly edited meanwhile (`edited[key] === true`): omitted, i.e. kept as typed.
// UNCONFIRMED/MISMATCH/WAIT results must never reach this helper.
export function protectionSeedAfterProof(op, current, edited = {}) {
  if (!protectionRequestValid(op) || !plainObject(current)) return null;
  const changes = canonicalChanges(op.changes);
  if (!changes) return null;
  const seed = {};
  for (const key of PRICE_KEYS) {
    if (edited?.[key] === true) continue;
    const native = current[key] == null ? '' : String(current[key]);
    if (!(key in changes)) { seed[key] = native; continue; }
    const proved = canonicalProtectionCurrent(changes[key]);
    seed[key] = canonicalProtectionCurrent(native) === proved ? native : (proved === '' ? '' : String(op.changes[key]));
  }
  return seed;
}
