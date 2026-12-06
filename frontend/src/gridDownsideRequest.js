// Binance Demo / Bybit Demo only: durable original identity of one ordinary LONG downside-protection
// SETTING save (ON/OFF + profit buffer). Thin binding of the shared core gridSettingRequest.js (same protocol as
// the auto-margin setting): the exact intent (account, coin, run, cycle generation, base downside
// revision, desired ON/OFF, EXACT canonical profit buffer text, request UUID) is stored and read back BEFORE the
// PUT and resolved only by an exact proof of the same original. Never resent; recovery = read-only lookup or an
// explicit seal. Configuration only: a setting proof is never proof of a native protective close (the existing
// worker keeps reacting to the existing policy as before). Live never uses this module.
//
// The profit buffer identity is decimal TEXT, never a JS Number: '0.35' and '0.3500' are the same intent, a
// value with more than 17/28 significant digits is kept exactly. The accepted range 0..100 is unchanged; no
// rounding is applied here. If the server persisted a different value (existing column rules), the proof shows
// it and the UI reports both values instead of a "saved as requested" success.

import { canonicalProtectionPrice } from './gridProtectionRequest.js';
import { GRID_DOWNSIDE_FACT_MISSING } from './gridAutoMarginPolicy.js';
import { createSettingRequestKind } from './gridSettingRequest.js';

export const DOWNSIDE_REQUEST_ACTION = 'DOWNSIDE_POLICY';
const BUFFER_MAX_LENGTH = 64; // same input bound as the server (exact text), not a rounding rule

// Existing wording: unconfirmed context = the existing downside stale text; invalid buffer = existing text.
export const DOWNSIDE_REQUEST_CONTEXT_BLOCKED = GRID_DOWNSIDE_FACT_MISSING;
export const DOWNSIDE_BUFFER_INVALID = 'Enter a profit buffer from 0 to 100% of the budget.';
export const DOWNSIDE_REQUEST_STORAGE_BLOCKED = 'The downside-exit protection setting was not sent: the browser did not allow saving the operation data. Allow site data storage and try again.';
export const DOWNSIDE_REQUEST_BUSY = 'The previous downside-exit protection setting save is not confirmed yet. Changes become available after its result.';
export const DOWNSIDE_REQUEST_SENDING = 'Saving the downside-exit protection setting. It is not sent again.';
export const DOWNSIDE_REQUEST_CHECKING = 'Checking the original downside-exit protection setting save. It is not sent again.';
export const DOWNSIDE_REQUEST_UNCERTAIN = 'No response to the downside-exit protection setting save was received. Checking the original request; it is not sent again.';
export const DOWNSIDE_REQUEST_NOT_FOUND = 'The server has not found the sent downside-exit protection setting save yet. This does not prove it will not arrive; it is not sent again. '
  + 'You can cancel the send: if the server has not accepted it yet, it will no longer be accepted. Cancelling does not undo a save that was already accepted — in that case we will show its result.';
export const DOWNSIDE_REQUEST_LOOKUP_FAILED = 'Checking the downside-exit protection setting save is temporarily unavailable. It is not sent again; press “Check again”.';
export const DOWNSIDE_REQUEST_SEALING = 'Cancelling the send of the downside-exit protection setting…';
export const DOWNSIDE_REQUEST_SEAL_FAILED = 'Could not cancel the send of the downside-exit protection setting. It was not sent again; check or cancel once more.';
export const DOWNSIDE_REQUEST_MISMATCH = 'The server returned a different downside-exit protection setting save. Changing this setting is blocked; refresh the page and check the card.';
export const DOWNSIDE_REQUEST_UNREADABLE = 'The browser data of the previous downside-exit protection setting save cannot be read. Changing this setting is blocked.';
export const DOWNSIDE_REQUEST_CLEAR_FAILED = 'The result of the downside-exit protection setting save was received, but the browser did not allow removing its record. '
  + 'Changing this setting is blocked: allow site data storage and refresh the page.';
export const DOWNSIDE_REQUEST_SUPERSEDED = 'the earlier downside-exit protection setting save is confirmed, but the setting has already changed. The current state is shown.';
export const DOWNSIDE_REQUEST_APPLIED_UNVERIFIED = 'the original downside-exit protection setting save is confirmed by the server, but the current card state could not be refreshed. Check the setting after the card refreshes.';
export const DOWNSIDE_REQUEST_REFUSED = 'the downside-exit protection setting was not saved:';
export const DOWNSIDE_REQUEST_SEALED = 'the send of the downside-exit protection setting was cancelled: the server had not accepted it, the setting was not changed.';
export const downsideRequestSentText = (op) => `Sent: ${op.enabled ? 'turn on' : 'turn off'} downside-exit protection, profit buffer ${op.profitBufferPct}% of the budget.`;
// Existing success wording of the downside save (unchanged).
export const downsideAppliedText = (symbol, enabled) => `${symbol}: ${enabled ? 'enabled' : 'off'} protection.`;
export const downsideAppliedDifferentText = (symbol, requested, applied) => `${symbol}: the downside-exit protection setting was saved, but the profit buffer was stored as ${applied}% of the budget instead of the sent ${requested}%. Check the setting.`;

// Exact decimal text -> canonical plain dot text by STRING arithmetic only (no Number/float of the value, no
// rounding, every significant digit kept). Syntax: optional +/-, digits with ONE separator ('.' or, when
// comma, ','; never both; leading/trailing separator allowed), optional e/E exponent. Any zero (including
// '-0', '0E-8', '0e-999999999') is '0' before the exponent is read; a negative non-zero value is invalid.
// Resource bound = the existing 64-character input/transport bound, applied to the trimmed input AND the
// produced plain text (checked before any allocation); an exponent of more than 3 significant digits cannot
// fit that bound for a non-zero value and is rejected explicitly. Never truncates; null = invalid.
const DECIMAL_TEXT = /^([+-]?)(\d*)(?:([.,])(\d*))?(?:[eE]([+-]?)(\d+))?$/;
const EXPONENT_DIGITS_MAX = 3;
function exactDecimalText(raw, comma) {
  if (typeof raw !== 'string') return null;
  const text = raw.trim();
  if (!text || text.length > BUFFER_MAX_LENGTH) return null;
  const match = DECIMAL_TEXT.exec(text);
  if (!match) return null;
  const [, sign, whole, separator = '', fraction = '', expSign, expDigits = ''] = match;
  if ((!whole && !fraction) || (separator === ',' && !comma)) return null;
  const all = whole + fraction;
  const first = all.search(/[1-9]/);
  if (first < 0) return '0';
  if (sign === '-') return null;
  const expText = expDigits.replace(/^0+/, '');
  if (expText.length > EXPONENT_DIGITS_MAX) return null;
  const exponent = expText ? (expSign === '-' ? -1 : 1) * Number.parseInt(expText, 10) : 0;
  const digits = all.slice(first, all.search(/0*$/));
  const point = whole.length - first + exponent; // decimal point position relative to digits[0]
  const length = point <= 0 ? 2 - point + digits.length : (point >= digits.length ? point : digits.length + 1);
  if (length > BUFFER_MAX_LENGTH) return null;
  let plain;
  if (point <= 0) plain = `0.${'0'.repeat(-point)}${digits}`;
  else if (point >= digits.length) plain = digits + '0'.repeat(point - digits.length);
  else plain = `${digits.slice(0, point)}.${digits.slice(point)}`;
  return canonicalProtectionPrice(plain);
}

// Exact canonical buffer text of a user draft: trims, accepts ONE decimal comma or dot, optional '+',
// leading/trailing separator and exponent (exact, see exactDecimalText); null = invalid or outside the
// existing 0..100 range. String input only.
export function downsideBufferText(raw) {
  const canonical = exactDecimalText(raw, true);
  if (canonical == null) return null;
  const [integer, fraction] = canonical.split('.');
  return integer.length < 3 || (integer === '100' && !fraction) ? canonical : null;
}

// Canonical text of the row's persisted buffer (server value as delivered; never rounded here). null = unknown.
// Plain dot text is read exactly as before; a delivered exponent form (JSON number 1e-8 -> '1e-8', Decimal
// zero '0E-8') is expanded exactly (dot only, no comma).
export const downsideRowBufferText = (value) => {
  const text = String(value ?? 0);
  return canonicalProtectionPrice(text) ?? exactDecimalText(text, false);
};

// Demo draft comparison (exact text, no Number): true when the draft differs from the latest saved value or is
// not a valid buffer (the shared handler then explains the existing validation text; nothing is sent).
export const downsideBufferChanged = (draft, rowValue) => {
  const text = downsideBufferText(String(draft ?? ''));
  return text == null || text !== downsideRowBufferText(rowValue);
};

const downsideBody = (op) => ({
  symbol: op.symbol, enabled: op.enabled, profitBufferPct: op.profitBufferPct, cycleGeneration: op.cycleGeneration,
  policyRevision: op.policyRevision, requestId: op.requestId, runId: op.runId,
});
const exactText = (value) => (typeof value === 'string' && canonicalProtectionPrice(value) === value ? value : null);

export const DOWNSIDE_REQUEST_KIND = createSettingRequestKind({
  action: DOWNSIDE_REQUEST_ACTION,
  storagePrefix: 'coinhelm.demo-downside-policy-requests.',
  revisionKey: 'downside_protection_revision',
  extraKeys: ['profitBufferPct'],
  validExtra: (op) => typeof op.profitBufferPct === 'string' && downsideBufferText(op.profitBufferPct) === op.profitBufferPct,
  sameExtra: (a, b) => a.profitBufferPct === b.profitBufferPct,
  extraFrom: ({ profitBufferPct }) => ({ profitBufferPct }),
  // Requested buffer echoed exactly; a not-applied proof never carries an applied value.
  proofExtra: (op, result) => result.profitBufferPct === op.profitBufferPct
    && (result.disposition === 'APPLIED' || result.appliedProfitBufferPct == null),
  // APPLIED: the value actually persisted (may differ from the requested text under the existing column rules).
  appliedExtra: (op, result) => {
    const applied = exactText(result.appliedProfitBufferPct);
    return applied == null ? null : { applied, exact: applied === op.profitBufferPct };
  },
  currentExtra: (current, applied) => current.profitBufferPct === applied.applied,
  // Fresh row shows exactly this original: RUNNING (the only status the save admits), same ON/OFF and the
  // persisted buffer of the proof (or the requested one when no proof step is given).
  // A fresh row without an actually delivered, readable buffer (missing/null) is unconfirmed — never the
  // legacy-form default 0 (downsideRowBufferText keeps that default for form comparison only).
  rowKnown: (row) => row.downside_profit_buffer_pct != null && downsideRowBufferText(row.downside_profit_buffer_pct) != null,
  rowShows: (op, row, step) => String(row.status ?? '').trim().toUpperCase() === 'RUNNING'
    && row.downside_protection_enabled === op.enabled
    && downsideRowBufferText(row.downside_profit_buffer_pct) === (step?.applied ?? op.profitBufferPct),
  put: (api, op, identity) => api.setMultiGridDownsidePolicy(op.symbol, op.enabled, op.profitBufferPct, op.cycleGeneration, op.policyRevision, identity),
  get: (api, requestId) => api.getMultiGridDownsidePolicyRequest(requestId),
  seal: (api, requestId, body) => api.sealMultiGridDownsidePolicyRequest(requestId, body),
  body: downsideBody,
  texts: {
    CONTEXT_BLOCKED: DOWNSIDE_REQUEST_CONTEXT_BLOCKED, STORAGE_BLOCKED: DOWNSIDE_REQUEST_STORAGE_BLOCKED,
    BUSY: DOWNSIDE_REQUEST_BUSY, SENDING: DOWNSIDE_REQUEST_SENDING, CHECKING: DOWNSIDE_REQUEST_CHECKING,
    UNCERTAIN: DOWNSIDE_REQUEST_UNCERTAIN, NOT_FOUND: DOWNSIDE_REQUEST_NOT_FOUND, LOOKUP_FAILED: DOWNSIDE_REQUEST_LOOKUP_FAILED,
    SEALING: DOWNSIDE_REQUEST_SEALING, SEAL_FAILED: DOWNSIDE_REQUEST_SEAL_FAILED, MISMATCH: DOWNSIDE_REQUEST_MISMATCH,
    UNREADABLE: DOWNSIDE_REQUEST_UNREADABLE, CLEAR_FAILED: DOWNSIDE_REQUEST_CLEAR_FAILED,
    SUPERSEDED: DOWNSIDE_REQUEST_SUPERSEDED, APPLIED_UNVERIFIED: DOWNSIDE_REQUEST_APPLIED_UNVERIFIED,
    REFUSED: DOWNSIDE_REQUEST_REFUSED, SEALED: DOWNSIDE_REQUEST_SEALED,
  },
  sentText: downsideRequestSentText,
  appliedNotice: (op, step) => (step.exact
    ? { severity: 'success', text: downsideAppliedText(op.symbol, op.enabled), result: true }
    : { severity: 'info', text: downsideAppliedDifferentText(op.symbol, op.profitBufferPct, step.applied), result: null }),
});
const K = DOWNSIDE_REQUEST_KIND;

export const downsideRequestValid = (op) => K.valid(op);
export const sameDownsideIntent = (a, b) => K.same(a, b);
export const readDownsideRequests = (accountId, storage) => K.readAll(accountId, storage);
export const readDownsideRequest = (accountId, symbol, storage) => K.read(accountId, symbol, storage);
export const saveDownsideRequest = (op, storage) => K.save(op, storage);
export const clearDownsideRequest = (op, storage) => K.clear(op, storage);
export const prepareDownsideRequest = ({ accountId, row, enabled, profitBufferPct } = {}, requestId) => K.prepare({ accountId, row, enabled, profitBufferPct }, requestId);
export const downsideRequestIdentity = (op) => K.identity(op);
export const downsideRequestBody = downsideBody;
export const downsideProofStep = (op, result) => K.proofStep(op, result);
export const downsideLookupFailure = (error) => K.lookupFailure(error);
export const downsideSnapshotState = (op, snapshot, step = null) => K.snapshotState(op, snapshot, step);
export const downsideSnapshotForm = (op, snapshot) => K.snapshotForm(op, snapshot);

// Shared per-workspace controller for the downside setting. submit(row, enabled, profitBufferPct) where
// profitBufferPct is the canonical text from downsideBufferText (never a Number).
export function createGridDownsideRequests(options) {
  const controller = K.createController(options);
  const submit = controller.submit;
  controller.submit = (row, enabled, profitBufferPct) => submit(row, enabled, { profitBufferPct });
  return controller;
}
