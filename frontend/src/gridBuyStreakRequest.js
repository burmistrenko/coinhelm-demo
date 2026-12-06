// Binance Demo / Bybit Demo only: durable original identity of one ordinary LONG BUY-streak limit
// SETTING save ("Pause BUY after buys without a sale"). Thin binding of the shared core gridSettingRequest.js
// (same protocol as the auto-margin and downside settings): the exact intent (account, coin,
// run, cycle generation, base BUY-streak revision, desired limit, request UUID) is stored and read back BEFORE
// the PUT and resolved only by an exact proof of the same original. Never resent by the application; recovery =
// read-only lookup or an explicit seal. Configuration only: a setting proof never proves a native BUY pause,
// resumption, count or protection health. Live never uses this module.
//
// The limit identity is an exact integer 1..2147483647, or null = OFF (`enabled` = limit !== null). The
// existing control keeps its own input validation/Number semantics; this module only refuses a value that is
// not exactly such an integer (no coercion, no rounding, no new numerical rule).

import { GRID_BUY_STREAK_FACT_MISSING } from './gridAutoMarginPolicy.js';
import { createSettingRequestKind } from './gridSettingRequest.js';

export const BUY_STREAK_REQUEST_ACTION = 'BUY_STREAK_POLICY';
export const BUY_STREAK_LIMIT_MAX = 2147483647; // existing accepted range (server model le=2147483647), unchanged

// Existing wording: unconfirmed context = the existing BUY-streak stale text.
export const BUY_STREAK_REQUEST_CONTEXT_BLOCKED = GRID_BUY_STREAK_FACT_MISSING;
export const BUY_STREAK_REQUEST_STORAGE_BLOCKED = 'The setting for pausing BUY after purchases without a sale was not sent: the browser did not allow saving the operation data. Allow site data storage and try again.';
export const BUY_STREAK_REQUEST_BUSY = 'The previous save of the setting for pausing BUY after purchases without a sale is not confirmed yet. Changes will be available once its result is known.';
export const BUY_STREAK_REQUEST_SENDING = 'Saving the setting for pausing BUY after purchases without a sale. It is not sent again.';
export const BUY_STREAK_REQUEST_CHECKING = 'Checking the original save of the setting for pausing BUY after purchases without a sale. It is not sent again.';
export const BUY_STREAK_REQUEST_UNCERTAIN = 'No response was received for saving the setting for pausing BUY after purchases without a sale. Checking the original request; it is not sent again.';
export const BUY_STREAK_REQUEST_NOT_FOUND = 'The server has not found the sent save of the setting for pausing BUY after purchases without a sale yet. This does not prove it will not arrive; it is not sent again. '
  + 'You can cancel the send: if the server has not accepted it yet, it will no longer be accepted. Cancelling does not undo a save that was already accepted — in that case we will show its result.';
export const BUY_STREAK_REQUEST_LOOKUP_FAILED = 'Checking the save of the setting for pausing BUY after purchases without a sale is temporarily unavailable. It is not sent again; press “Check again”.';
export const BUY_STREAK_REQUEST_SEALING = 'Cancelling the send of the setting for pausing BUY after purchases without a sale…';
export const BUY_STREAK_REQUEST_SEAL_FAILED = 'Could not cancel the send of the setting for pausing BUY after purchases without a sale. It was not sent again; check or cancel once more.';
export const BUY_STREAK_REQUEST_MISMATCH = 'The server returned a different save of the setting for pausing BUY after purchases without a sale. Changing this setting is blocked; reload the page and check the card.';
export const BUY_STREAK_REQUEST_UNREADABLE = 'The browser data of the previous save of the setting for pausing BUY after purchases without a sale cannot be read. Changing this setting is blocked.';
export const BUY_STREAK_REQUEST_CLEAR_FAILED = 'The result of saving the setting for pausing BUY after purchases without a sale was received, but the browser did not allow deleting its record. '
  + 'Changing this setting is blocked: allow site data storage and refresh the page.';
export const BUY_STREAK_REQUEST_SUPERSEDED = 'the earlier save of the setting for pausing BUY after purchases without a sale is confirmed, but the setting has changed since. The current state is shown.';
export const BUY_STREAK_REQUEST_APPLIED_UNVERIFIED = 'the original save of the setting for pausing BUY after purchases without a sale is confirmed by the server, but the current card state could not be refreshed. Check the setting after the card refreshes.';
export const BUY_STREAK_REQUEST_REFUSED = 'the setting for pausing BUY after purchases without a sale was not saved:';
export const BUY_STREAK_REQUEST_SEALED = 'the send of the setting for pausing BUY after purchases without a sale was cancelled: the server had not accepted it, the setting is unchanged.';
export const buyStreakRequestSentText = (op) => (op.limit === null
  ? 'Sent: turn off the BUY pause after purchases without a sale.'
  : `Sent: pause BUY after ${op.limit} BUY cells in a row without a sale.`);
// Existing success wording of the BUY-streak control (unchanged texts of GridBuyStreakControl).
export const BUY_STREAK_SAVED_ON = 'Setting saved. The bot will apply the protection at the next check.';
export const BUY_STREAK_SAVED_OFF = 'Setting saved. Protection is off. The bot will check BUY restoration; a manual pause is kept.';
export const buyStreakAppliedText = (symbol, limit) => `${symbol}: ${limit === null ? BUY_STREAK_SAVED_OFF : BUY_STREAK_SAVED_ON}`;

const hasOwn = (value, key) => Boolean(value) && typeof value === 'object' && Object.prototype.hasOwnProperty.call(value, key);
// Exact limit identity: null (OFF) or a safe integer 1..2147483647. No Number() coercion here.
export const buyStreakLimitExact = (limit) => limit === null
  || (Number.isSafeInteger(limit) && limit >= 1 && limit <= BUY_STREAK_LIMIT_MAX);

const buyStreakBody = (op) => ({
  symbol: op.symbol, limit: op.limit, cycleGeneration: op.cycleGeneration, revision: op.policyRevision,
  requestId: op.requestId, runId: op.runId,
});

export const BUY_STREAK_REQUEST_KIND = createSettingRequestKind({
  action: BUY_STREAK_REQUEST_ACTION,
  storagePrefix: 'coinhelm.demo-buy-streak-policy-requests.',
  revisionKey: 'buy_streak_revision',
  extraKeys: ['limit'],
  validExtra: (op) => buyStreakLimitExact(op.limit) && op.enabled === (op.limit !== null),
  sameExtra: (a, b) => a.limit === b.limit,
  extraFrom: ({ limit }) => ({ limit }),
  // Requested limit echoed exactly (int or null); a not-applied proof never carries an applied value.
  proofExtra: (op, result) => hasOwn(result, 'limit') && result.limit === op.limit
    && (result.disposition === 'APPLIED' || result.appliedLimit == null),
  // APPLIED: the limit actually persisted must equal the requested one exactly (else MISMATCH, blocked).
  appliedExtra: (op, result) => (hasOwn(result, 'appliedLimit') && result.appliedLimit === op.limit ? { appliedLimit: op.limit } : null),
  currentExtra: (current, applied) => hasOwn(current, 'limit') && current.limit === applied.appliedLimit,
  // A fresh row must actually deliver its own buy_streak_limit: explicit null is a known OFF; a missing/undefined
  // or non-integer value is UNKNOWN (never treated as OFF, never success). Worker count/state is not compared.
  rowKnown: (row) => hasOwn(row, 'buy_streak_limit') && (row.buy_streak_limit === null || Number.isSafeInteger(row.buy_streak_limit)),
  rowShows: (op, row) => String(row.status ?? '').trim().toUpperCase() === 'RUNNING' && row.buy_streak_limit === op.limit,
  put: (api, op, identity) => api.setGridBuyStreakPolicy({ symbol: op.symbol, limit: op.limit, cycleGeneration: op.cycleGeneration,
    revision: op.policyRevision, requestId: identity.requestId, runId: identity.runId }),
  get: (api, requestId) => api.getGridBuyStreakPolicyRequest(requestId),
  seal: (api, requestId, body) => api.sealGridBuyStreakPolicyRequest(requestId, body),
  body: buyStreakBody,
  texts: {
    CONTEXT_BLOCKED: BUY_STREAK_REQUEST_CONTEXT_BLOCKED, STORAGE_BLOCKED: BUY_STREAK_REQUEST_STORAGE_BLOCKED,
    BUSY: BUY_STREAK_REQUEST_BUSY, SENDING: BUY_STREAK_REQUEST_SENDING, CHECKING: BUY_STREAK_REQUEST_CHECKING,
    UNCERTAIN: BUY_STREAK_REQUEST_UNCERTAIN, NOT_FOUND: BUY_STREAK_REQUEST_NOT_FOUND, LOOKUP_FAILED: BUY_STREAK_REQUEST_LOOKUP_FAILED,
    SEALING: BUY_STREAK_REQUEST_SEALING, SEAL_FAILED: BUY_STREAK_REQUEST_SEAL_FAILED, MISMATCH: BUY_STREAK_REQUEST_MISMATCH,
    UNREADABLE: BUY_STREAK_REQUEST_UNREADABLE, CLEAR_FAILED: BUY_STREAK_REQUEST_CLEAR_FAILED,
    SUPERSEDED: BUY_STREAK_REQUEST_SUPERSEDED, APPLIED_UNVERIFIED: BUY_STREAK_REQUEST_APPLIED_UNVERIFIED,
    REFUSED: BUY_STREAK_REQUEST_REFUSED, SEALED: BUY_STREAK_REQUEST_SEALED,
  },
  sentText: buyStreakRequestSentText,
  appliedNotice: (op) => ({ severity: 'success', text: buyStreakAppliedText(op.symbol, op.limit), result: true }),
});
const K = BUY_STREAK_REQUEST_KIND;

export const buyStreakRequestValid = (op) => K.valid(op);
export const sameBuyStreakIntent = (a, b) => K.same(a, b);
export const readBuyStreakRequests = (accountId, storage) => K.readAll(accountId, storage);
export const readBuyStreakRequest = (accountId, symbol, storage) => K.read(accountId, symbol, storage);
export const saveBuyStreakRequest = (op, storage) => K.save(op, storage);
export const clearBuyStreakRequest = (op, storage) => K.clear(op, storage);
export const prepareBuyStreakRequest = ({ accountId, row, limit } = {}, requestId) => K.prepare({ accountId, row, enabled: limit !== null, limit }, requestId);
export const buyStreakRequestIdentity = (op) => K.identity(op);
export const buyStreakRequestBody = buyStreakBody;
export const buyStreakProofStep = (op, result) => K.proofStep(op, result);
export const buyStreakSnapshotState = (op, snapshot, step = null) => K.snapshotState(op, snapshot, step);
export const buyStreakSnapshotForm = (op, snapshot) => K.snapshotForm(op, snapshot);

// Shared per-workspace controller for the BUY-streak setting. submit(row, limit) where limit is the exact
// integer or null (OFF). Returns true / false / null exactly like the shared core.
export function createGridBuyStreakRequests(options) {
  const controller = K.createController(options);
  const submit = controller.submit;
  controller.submit = (row, limit) => submit(row, limit !== null, { limit });
  return controller;
}
