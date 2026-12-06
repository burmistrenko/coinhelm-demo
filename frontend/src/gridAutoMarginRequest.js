// Binance Demo / Bybit Demo only: durable original identity of one auto-margin policy
// SETTING save (configuration only — never a margin transfer, order or exchange action; a setting proof
// never confirms a transfer).
//
// The exact intent (account, coin, run, cycle generation, base policy revision, desired ON/OFF, request
// UUID) is persisted per account+coin BEFORE the PUT and resolved ONLY by an exact proof of the same
// original (PUT/lookup/seal result echoing every bound field). A lost response, ANY received HTTP error
// (incl. 401/403/404/409), a timeout or a failed lookup is never permission to send again and never, by
// itself, proof of refusal. The PUT is never resent; recovery is the read-only lookup of the same UUID or
// an explicit user seal. Live never uses this module (legacy behaviour unchanged). No amount, threshold
// or reserve is computed here.
//
// the protocol lives in the shared core gridSettingRequest.js (also bound by the downside
// setting). This module is its thin auto-margin binding: exports, storage key, texts and behaviour unchanged.

import { autoMarginStatus } from './gridAutoMarginStatus.js';
import {
  SETTING_REQUEST_CHECK_LABEL, SETTING_REQUEST_SEAL_LABEL, SETTING_REQUEST_STATES, createSettingRequestKind,
} from './gridSettingRequest.js';

export const AUTO_MARGIN_REQUEST_ACTION = 'AUTO_MARGIN_POLICY';

// Existing wording (same as the backend STALE refusal): reused for an unconfirmed context.
export const AUTO_MARGIN_REQUEST_CONTEXT_BLOCKED = 'The cycle or auto margin setting changed. Refresh the card.';
export const AUTO_MARGIN_REQUEST_STORAGE_BLOCKED = 'The auto top-up setting was not sent: the browser did not allow saving the operation data. Allow site data storage and try again.';
export const AUTO_MARGIN_REQUEST_BUSY = 'The previous auto top-up setting save is not confirmed yet. Changes will be available once its result is known.';
export const AUTO_MARGIN_REQUEST_SENDING = 'Saving the auto top-up setting. It is not sent again.';
export const AUTO_MARGIN_REQUEST_CHECKING = 'Checking the original auto top-up setting save. It is not sent again.';
export const AUTO_MARGIN_REQUEST_UNCERTAIN = 'No response was received for the auto top-up setting save. Checking the original request; it is not sent again.';
export const AUTO_MARGIN_REQUEST_NOT_FOUND = 'The server has not found the sent auto top-up setting save yet. This does not prove it will not arrive; it is not sent again.  '
  + 'You can cancel the send: if the server has not accepted it yet, it will no longer be accepted. Cancelling does not undo a save that was already accepted — in that case we will show its result.';
export const AUTO_MARGIN_REQUEST_LOOKUP_FAILED = 'Checking the auto top-up setting save is temporarily unavailable. It is not sent again; press “Check again”.';
export const AUTO_MARGIN_REQUEST_SEALING = 'Cancelling the auto top-up setting send…';
export const AUTO_MARGIN_REQUEST_SEAL_FAILED = 'Could not cancel the auto top-up setting send. It was not sent again; check or cancel once more.';
export const AUTO_MARGIN_REQUEST_MISMATCH = 'The server returned a different auto top-up setting save. Changing this setting is blocked; refresh the page and check the card.';
export const AUTO_MARGIN_REQUEST_UNREADABLE = 'The browser data of the previous auto top-up setting save cannot be read. Changing this setting is blocked.';
export const AUTO_MARGIN_REQUEST_CLEAR_FAILED = 'The result of the auto top-up setting save was received, but the browser did not allow deleting its record.  '
  + 'Changing this setting is blocked: allow site data storage and refresh the page.';
export const AUTO_MARGIN_REQUEST_SUPERSEDED = 'the earlier auto top-up setting save is confirmed, but the setting has already changed. The current state is shown.';
// Historical receipt only: the original was saved, but the CURRENT card state was not confirmed after
// the refresh (refresh failed or was superseded). Never claims the current ON/OFF value.
export const AUTO_MARGIN_REQUEST_APPLIED_UNVERIFIED = 'the server confirmed the original auto top-up setting save, but the current card state could not be refreshed. Check the setting after the card refreshes.';
export const AUTO_MARGIN_REQUEST_REFUSED = 'the auto top-up setting was not saved:';
export const AUTO_MARGIN_REQUEST_SEALED = 'sending of the auto top-up setting was cancelled: the server had not accepted it, the setting was not changed.';
export const AUTO_MARGIN_REQUEST_CHECK_LABEL = SETTING_REQUEST_CHECK_LABEL;
export const AUTO_MARGIN_REQUEST_SEAL_LABEL = SETTING_REQUEST_SEAL_LABEL;
export const autoMarginRequestSentText = (op) => `Sent: ${op.enabled ? 'turn on' : 'turn off'} auto top-up.`;
export const autoMarginAppliedText = (symbol, enabled) => `${symbol}: auto margin top-up ${enabled ? 'enabled' : 'off'}.`;
export const AUTO_MARGIN_REQUEST_STATES = SETTING_REQUEST_STATES;

const autoMarginBody = (op) => ({
  symbol: op.symbol, enabled: op.enabled, cycleGeneration: op.cycleGeneration, policyRevision: op.policyRevision,
  requestId: op.requestId, runId: op.runId,
});

export const AUTO_MARGIN_REQUEST_KIND = createSettingRequestKind({
  action: AUTO_MARGIN_REQUEST_ACTION,
  storagePrefix: 'coinhelm.demo-auto-margin-policy-requests.',
  revisionKey: 'auto_margin_revision',
  // POSITION_ONLY: the effective ON/OFF is the shared card status (retained permission of THIS cycle
  // generation), never the raw flag. Receipt classification only; worker/rules untouched.
  rowShows: (op, row) => row.auto_margin_enabled === op.enabled
    && !(String(row.status ?? '').trim().toUpperCase() === 'POSITION_ONLY' && autoMarginStatus(row).enabled !== op.enabled),
  put: (api, op, identity) => api.setMultiGridAutoMarginPolicy(op.symbol, op.enabled, op.cycleGeneration, op.policyRevision, identity),
  get: (api, requestId) => api.getMultiGridAutoMarginPolicyRequest(requestId),
  seal: (api, requestId, body) => api.sealMultiGridAutoMarginPolicyRequest(requestId, body),
  body: autoMarginBody,
  texts: {
    CONTEXT_BLOCKED: AUTO_MARGIN_REQUEST_CONTEXT_BLOCKED, STORAGE_BLOCKED: AUTO_MARGIN_REQUEST_STORAGE_BLOCKED,
    BUSY: AUTO_MARGIN_REQUEST_BUSY, SENDING: AUTO_MARGIN_REQUEST_SENDING, CHECKING: AUTO_MARGIN_REQUEST_CHECKING,
    UNCERTAIN: AUTO_MARGIN_REQUEST_UNCERTAIN, NOT_FOUND: AUTO_MARGIN_REQUEST_NOT_FOUND, LOOKUP_FAILED: AUTO_MARGIN_REQUEST_LOOKUP_FAILED,
    SEALING: AUTO_MARGIN_REQUEST_SEALING, SEAL_FAILED: AUTO_MARGIN_REQUEST_SEAL_FAILED, MISMATCH: AUTO_MARGIN_REQUEST_MISMATCH,
    UNREADABLE: AUTO_MARGIN_REQUEST_UNREADABLE, CLEAR_FAILED: AUTO_MARGIN_REQUEST_CLEAR_FAILED,
    SUPERSEDED: AUTO_MARGIN_REQUEST_SUPERSEDED, APPLIED_UNVERIFIED: AUTO_MARGIN_REQUEST_APPLIED_UNVERIFIED,
    REFUSED: AUTO_MARGIN_REQUEST_REFUSED, SEALED: AUTO_MARGIN_REQUEST_SEALED,
  },
  sentText: autoMarginRequestSentText,
  appliedNotice: (op) => ({ severity: 'success', text: autoMarginAppliedText(op.symbol, op.enabled), result: true }),
});
const K = AUTO_MARGIN_REQUEST_KIND;

export const autoMarginRequestValid = (op) => K.valid(op);
// Same original intent: identity and every bound field (UUIDs case-insensitive; exact int/boolean).
export const sameAutoMarginIntent = (a, b) => K.same(a, b);
// All stored originals of one account: { state: 'OK', entries, unreadable } | UNREADABLE | UNAVAILABLE.
export const readAutoMarginRequests = (accountId, storage) => K.readAll(accountId, storage);
// { state: 'NONE' | 'PENDING' | 'UNREADABLE' | 'UNAVAILABLE', op }
export const readAutoMarginRequest = (accountId, symbol, storage) => K.read(accountId, symbol, storage);
// Writes `op` ONLY into an empty slot (identical intent accepted unchanged); verified by reading it back.
export const saveAutoMarginRequest = (op, storage) => K.save(op, storage);
// Removes ONLY this identity (verified); false = storage error (the caller keeps the original blocked).
export const clearAutoMarginRequest = (op, storage) => K.clear(op, storage);
// Builds the intent from the displayed row the user acted on; null = safe block (no coercion).
export const prepareAutoMarginRequest = ({ accountId, row, enabled } = {}, requestId) => K.prepare({ accountId, row, enabled }, requestId);
export const autoMarginRequestIdentity = (op) => K.identity(op);
export const autoMarginRequestBody = autoMarginBody;
// Exact proof of the stored original: APPLIED (current) / REFUSED / SEALED / MISMATCH.
export const autoMarginProofStep = (op, result) => K.proofStep(op, result);
export const autoMarginLookupFailure = (error) => K.lookupFailure(error);
// Fresh Grid state RETURNED by the refresh: CURRENT / HISTORY / SUPERSEDED / UNKNOWN.
export const autoMarginSnapshotState = (op, snapshot) => K.snapshotState(op, snapshot);
// Proved NOT-saved original: SAME / OTHER / UNKNOWN.
export const autoMarginSnapshotForm = (op, snapshot) => K.snapshotForm(op, snapshot);

// Framework-free controller shared by every caller of the Grid workspace (protection window, Lifebuoy).
// See createGridSettingRequests for options and return values (unchanged semantics).
export const createGridAutoMarginRequests = (options) => K.createController(options);
