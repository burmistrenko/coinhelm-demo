// Binance Demo / Bybit Demo only, ordinary LONG manual ADD_MARGIN: durable identity of ONE reviewed
// margin top-up. The original (UUID + account + run + coin + cycle generation + EXACT reviewed quote amount text)
// is persisted per account+coin and read back BEFORE the POST, and resolved only through an exact proof of the
// same original (POST/lookup/seal result echoing every bound value and the command number). A lost response, ANY
// received error status (incl. 404/409), a timeout or a failed lookup is never permission to send the top-up
// again and never, by itself, proof that it was refused or not sent; an unchanged native balance is no proof
// either. Live never uses this module (legacy behaviour unchanged). No amount is computed or rounded here: the
// stored amount is the quote's own text (the existing 4-decimal round-down happens on the server).
import { symbolRequestStorage } from './gridCommandRequest.js';
import { canonicalProtectionPrice } from './gridProtectionRequest.js';

const PREFIX = 'coinhelm.demo-margin-requests.';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SYMBOL = /^[A-Z0-9]{3,30}$/;
const KEYS = ['accountId', 'symbol', 'requestId', 'runId', 'cycleGeneration', 'amountUsdt', 'commandId'];

export const MARGIN_REQUEST_STORAGE_BLOCKED = 'The margin top-up was not sent: the browser did not allow the operation data to be saved. Allow site data storage and calculate the top-up again.';
export const MARGIN_REQUEST_CONTEXT_BLOCKED = 'The margin top-up was not sent: the cycle or the calculated amount is not confirmed. Calculate the top-up again.';
export const MARGIN_REQUEST_BUSY = 'The previous margin top-up for this coin is not confirmed yet. A new top-up will be available after its result.';
export const MARGIN_REQUEST_UNCERTAIN = 'The submission result is not confirmed. Checking whether the margin top-up was accepted; it is not sent again.';
export const MARGIN_REQUEST_CHECKING = 'The margin top-up was accepted. Waiting for the result; a new top-up will be available after it.';
export const MARGIN_REQUEST_ACCEPTED = 'The exchange accepted the margin transfer. Waiting for the operation to finish; the transfer is not sent again.';
export const MARGIN_REQUEST_NOT_FOUND = 'The server has not found the submitted margin top-up yet. It is not sent again. '
  + 'You can cancel this submission: if the server has not accepted it yet, it will no longer be accepted. '
  + 'Cancelling does not stop a top-up that was already accepted — in that case its result will be shown.';
// 404 for an original whose admission was already proved (its command number is known): never "maybe not
// accepted". The seal action stays available and, for an admitted original, only returns its result.
export const MARGIN_REQUEST_NOT_FOUND_ADMITTED = 'The server has already accepted this margin top-up, but the check cannot find it yet. It is not sent again; checking continues.';
export const MARGIN_REQUEST_SEAL_ADMITTED_NOTE = 'Cancelling does not stop a top-up that was already accepted — it only shows its result.';
export const MARGIN_REQUEST_LOOKUP_FAILED = 'The margin top-up check is temporarily unavailable. It is not sent again; checking continues.';
export const MARGIN_REQUEST_MISMATCH = 'The server returned a different margin top-up. A new top-up is blocked; check the position margin on the exchange.';
export const MARGIN_REQUEST_UNREADABLE = 'The browser data of the previous margin top-up cannot be read. A new top-up is blocked; check the position margin on the exchange.';
export const MARGIN_REQUEST_CLEAR_FAILED = 'The result of the previous margin top-up was received, but the browser did not allow its record to be deleted. '
  + 'A new top-up is blocked: allow site data storage and refresh the page.';
export const MARGIN_REQUEST_UNCONFIRMED = 'The margin top-up result on the exchange is not confirmed: the transfer may have been made. It is not sent again; a new top-up is blocked until the position margin is reconciled with the exchange.';
export const MARGIN_REQUEST_SEALED = 'The margin top-up submission was cancelled: the server had not accepted it, and no transfer was made for it. To top up again, calculate a new top-up.';
export const MARGIN_REQUEST_REFUSED = 'The server did not accept the margin top-up. No transfer was made for it. To top up again, calculate a new top-up.';
export const MARGIN_REQUEST_NOT_SENT = 'The margin top-up was not completed: the transfer was not sent to the exchange. To top up again, calculate a new top-up.';
export const MARGIN_REQUEST_REJECTED = 'The exchange rejected the margin transfer. To top up again, calculate a new top-up.';

// state -> [text, severity]. A normal wait of an admitted original (CHECKING, ACCEPTED) is info; uncertainty /
// not-found / failed check / unconfirmed transfer is warning; a contradiction or unreadable record is error.
export const MARGIN_RECOVERY_STATES = Object.freeze({
  UNCERTAIN: [MARGIN_REQUEST_UNCERTAIN, 'warning'],
  CHECKING: [MARGIN_REQUEST_CHECKING, 'info'],
  ACCEPTED: [MARGIN_REQUEST_ACCEPTED, 'info'],
  NOT_FOUND: [MARGIN_REQUEST_NOT_FOUND, 'warning'],
  LOOKUP_FAILED: [MARGIN_REQUEST_LOOKUP_FAILED, 'warning'],
  MISMATCH: [MARGIN_REQUEST_MISMATCH, 'error'],
  UNREADABLE: [MARGIN_REQUEST_UNREADABLE, 'error'],
  CLEAR_FAILED: [MARGIN_REQUEST_CLEAR_FAILED, 'warning'],
  UNCONFIRMED: [MARGIN_REQUEST_UNCONFIRMED, 'warning'],
});
// Proved terminal results of the original: only these release it (a new top-up then needs a new quote and consent).
export const MARGIN_FINAL_KINDS = Object.freeze(['DONE', 'NOT_SENT', 'REJECTED', 'REFUSED', 'SEALED']);

const plainObject = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const lower = (value) => String(value ?? '').toLowerCase();

// Exact positive decimal canonical text (same exact algorithm as the TP/SL identity, no float): null = invalid.
export function canonicalMarginAmount(text) {
  const value = canonicalProtectionPrice(text);
  return value == null || value === '0' ? null : value;
}

export function marginRequestValid(op) {
  return Boolean(plainObject(op) && Object.keys(op).length === KEYS.length && KEYS.every((key) => key in op)
    && typeof op.accountId === 'string' && op.accountId
    && typeof op.symbol === 'string' && SYMBOL.test(op.symbol)
    && typeof op.requestId === 'string' && UUID.test(op.requestId)
    && typeof op.runId === 'string' && UUID.test(op.runId)
    && typeof op.cycleGeneration === 'string' && UUID.test(op.cycleGeneration)
    && typeof op.amountUsdt === 'string' && canonicalMarginAmount(op.amountUsdt) === op.amountUsdt
    && (op.commandId == null || (Number.isSafeInteger(op.commandId) && op.commandId > 0)));
}

// Same original intent: identity, account, run, coin, generation and exact amount. The command number is NOT
// part of the intent.
export function sameMarginIntent(a, b) {
  return Boolean(marginRequestValid(a) && marginRequestValid(b)
    && lower(a.requestId) === lower(b.requestId) && a.accountId === b.accountId && a.symbol === b.symbol
    && lower(a.runId) === lower(b.runId) && lower(a.cycleGeneration) === lower(b.cycleGeneration)
    && a.amountUsdt === b.amountUsdt);
}

const store = symbolRequestStorage(PREFIX, { valid: marginRequestValid, same: sameMarginIntent });
// { state: 'NONE' | 'PENDING' | 'UNREADABLE' | 'UNAVAILABLE', op }
export const readMarginRequest = (accountId, symbol, storage) => store.read(accountId, symbol, storage);
export const saveMarginRequest = (op, storage) => store.save(op, storage);
export const clearMarginRequest = (op, storage) => store.clear(op, storage);
export const readMarginStored = (op, storage) => store.stored(op, storage);

// Same limit as the server field `reviewedAmountUsdt` (GridMarginAddRequest max_length=64).
export const MARGIN_AMOUNT_TEXT_MAX = 64;

// Builds the original from the exact reviewed quote TEXT and the pinned context; null = safe block. The server
// quote returns the amount as text; a JavaScript Number may already be rounded, so it is never accepted as the
// exact reviewed amount (no String(Number) blessing, no rounding here).
export function prepareMarginRequest({ accountId, symbol, runId, cycleGeneration, quote } = {}, requestId) {
  const raw = quote?.amountUsdt;
  const exact = typeof raw === 'string' && raw.length > 0 && raw.length <= MARGIN_AMOUNT_TEXT_MAX
    ? canonicalMarginAmount(raw) : null;
  const op = {
    accountId: String(accountId ?? ''), symbol: String(symbol ?? ''), requestId: String(requestId ?? ''),
    runId: String(runId ?? ''), cycleGeneration: String(cycleGeneration ?? ''),
    amountUsdt: exact != null && exact.length <= MARGIN_AMOUNT_TEXT_MAX ? exact : null,
    commandId: null,
  };
  return marginRequestValid(op) ? op : null;
}

// Transport: the legacy body keeps { symbol, amountUsdt }; the identity carries the pinned context and the exact
// reviewed amount text (the server refuses a body amount that differs from it).
export const marginRequestIdentity = (op) => ({
  requestId: op.requestId, runId: op.runId, cycleGeneration: op.cycleGeneration, reviewedAmountUsdt: op.amountUsdt,
});
export const marginRequestPayload = (op) => ({ symbol: op.symbol, amountUsdt: op.amountUsdt });

export const marginRequestMatchesContext = (op, { accountId, symbol, runId, cycleGeneration } = {}) => Boolean(op)
  && op.accountId === String(accountId ?? '') && op.symbol === symbol
  && lower(op.runId) === lower(runId) && lower(op.cycleGeneration) === lower(cycleGeneration);

// No received status proves anything by itself; 404 = "not found yet" (the original may still be in flight).
export const marginLookupFailure = (error) => (error?.status === 404 ? 'NOT_FOUND' : 'LOOKUP_FAILED');

// Exact lifecycle each outcome may carry: outcome -> status -> admissible durable `transferState` values (the
// server's grid_margin_requests.margin_outcome). The native ACK is REQUIRED for DONE/ACCEPTED, explicit REJECTED
// for REJECTED, and its absence (null) for PENDING/NOT_SENT. Any other combination (e.g. DONE + UNCERTAIN/null,
// NOT_SENT + SUBMITTING, missing transferState) contradicts itself and is MISMATCH: never a release.
const OUTCOME_LIFECYCLE = {
  PENDING: { PENDING: [null], PROCESSING: [null] },
  ACCEPTED: { PROCESSING: ['ACCEPTED'], ERROR: ['ACCEPTED'] },
  DONE: { DONE: ['ACCEPTED'] },
  NOT_SENT: { ERROR: [null] },
  REJECTED: { ERROR: ['REJECTED'] },
  // Kept, never released: the transfer may have reached the exchange, or the server itself reports a DONE
  // without its native ACK as UNCONFIRMED.
  UNCONFIRMED: {
    PENDING: ['SUBMITTING', 'UNCERTAIN'], PROCESSING: ['SUBMITTING', 'UNCERTAIN'],
    ERROR: ['SUBMITTING', 'UNCERTAIN'], DONE: [null, 'SUBMITTING', 'UNCERTAIN', 'REJECTED'],
  },
};
export const marginLifecycleConsistent = (result) => Boolean(plainObject(result) && 'transferState' in result
  && (result.transferState === null || typeof result.transferState === 'string')
  && OUTCOME_LIFECYCLE[result.outcome]?.[result.status]?.includes(result.transferState));

// Interprets a POST/lookup/seal result for the stored original. Kinds: WAIT (admitted, not started), ACCEPTED
// (native transfer acknowledged, not finished), UNCONFIRMED (may have reached the exchange; kept), DONE, NOT_SENT,
// REJECTED, REFUSED, SEALED (proved terminal) and MISMATCH. A result proves the original only when it echoes the
// exact identity, context, amount and (once known) command number; anything else is MISMATCH, never success.
export function marginLookupStep(op, result) {
  const mismatch = { kind: 'MISMATCH', op };
  if (!marginRequestValid(op) || !plainObject(result) || result.action !== 'ADD_MARGIN') return mismatch;
  for (const key of ['requestId', 'accountId', 'runId', 'cycleGeneration']) {
    if (typeof result[key] !== 'string' || !result[key] || lower(result[key]) !== lower(op[key])) return mismatch;
  }
  if (result.symbol !== op.symbol || typeof result.amountUsdt !== 'string'
    || canonicalMarginAmount(result.amountUsdt) !== op.amountUsdt
    || !Number.isSafeInteger(result.commandId) || result.commandId <= 0
    || (op.commandId != null && result.commandId !== op.commandId)) return mismatch;
  const identified = op.commandId == null ? { ...op, commandId: result.commandId } : op;
  const message = typeof result.error === 'string' ? result.error : '';
  if (result.sealed === true) {
    // A tombstone was never admitted: no native transfer state may exist for it.
    if (result.status !== 'ERROR' || !['SEALED', 'REFUSED'].includes(result.disposition)
      || result.outcome !== result.disposition || result.transferState !== null) return mismatch;
    return { kind: result.disposition, op: identified, message };
  }
  if (result.sealed !== false || result.disposition != null) return mismatch;
  if (!marginLifecycleConsistent(result)) return mismatch;
  return { kind: result.outcome === 'PENDING' ? 'WAIT' : result.outcome, op: identified, message };
}

// View model for the shared GridSettingRecovery alert (read-only check runs automatically; seal only after
// "not found"). UNCONFIRMED stops the automatic reading, so it offers the shared read-only "check again" of the
// SAME original (one GET lookup; never a resend). Text states the situation; colour is not the only cue.
export function marginRecoveryView(state, op, { sealing = false, checking = false } = {}) {
  const entry = MARGIN_RECOVERY_STATES[state];
  if (!entry) return null;
  const valid = marginRequestValid(op);
  const sent = valid ? ` Sent: ${op.amountUsdt} USDT.` : '';
  // Same state, hold and seal mechanics; only the wording differs once admission is proved (command number known).
  const base = state === 'NOT_FOUND' && valid && op.commandId != null
    ? `${MARGIN_REQUEST_NOT_FOUND_ADMITTED} ${MARGIN_REQUEST_SEAL_ADMITTED_NOTE}` : entry[0];
  return { text: `${base}${sent}`, severity: entry[1], canCheck: state === 'UNCONFIRMED' && valid,
    canSeal: state === 'NOT_FOUND' && valid, busy: Boolean(sealing || checking) };
}
