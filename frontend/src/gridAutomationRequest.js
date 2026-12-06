// Binance Demo / Bybit Demo only: durable original identity of one ordinary LONG Grid automation
// SETTING save (both switches: `shift` and `extra_sell`). Thin binding of the shared core gridSettingRequest.js
// (same protocol as the/0217/0228 settings): the exact intent (account, coin, run, cycle generation, base
// automation revision, control, strict boolean, request UUID) is stored and read back BEFORE the PUT, in ONE
// per-account+coin slot shared by both switches, and resolved only by an exact proof of the same original.
// Configuration only: a setting proof never proves a native shift/amendment/extra SELL. Live never uses this.
//
// Transport: the identified PUT is wrapped with the EXISTING busy-only helper `saveGridAutomation` (unchanged):
// only the exact pre-write BUSY refusal (server rolled back, nothing stored) is retried, with the SAME UUID/body,
// for at most 120 s / 1 s apart, and only while the LATEST predicate (mounted controller, same account/view,
// caller readiness) holds. Every other error/timeout/lost response is never resent by the application: the
// shared core reads the same original read-only (or the user seals it).
//
// Receipt projection ( immediate pencil gate): an EXACT APPLIED proof of THIS stored original whose
// server-side `current` still equals the applied revision is handed to `onReceipt(op, step)` as soon as it
// arrives (PUT/lookup/seal), BEFORE the shared core waits for its fresh Grid read. The receiver projects ONLY the
// accepted setting into the workspace row (it re-checks account/run/generation/base revision itself). "Saved" is
// still only the shared core's verified result after the fresh current read.

import { GRID_AUTOMATION_FACT_MISSING } from './gridAutoMarginPolicy.js';
import { GRID_AUTOMATION_CONTROL_KEYS } from './gridAutomationConfirmedState.js';
import { saveGridAutomation } from './gridAutomationSave.js';
import { createSettingRequestKind, plainObject, sameSettingUuid } from './gridSettingRequest.js';

export const AUTOMATION_REQUEST_ACTION = 'AUTOMATION_POLICY';

// Existing wording: unconfirmed context = the existing automation stale text.
export const AUTOMATION_REQUEST_CONTEXT_BLOCKED = GRID_AUTOMATION_FACT_MISSING;
export const AUTOMATION_REQUEST_STORAGE_BLOCKED = 'The Grid automation setting was not sent: the browser did not allow the operation data to be saved. Allow site data storage and try again.';
export const AUTOMATION_REQUEST_BUSY = 'The previous Grid automation setting save is not confirmed yet. Changes become available once its result is known.';
export const AUTOMATION_REQUEST_SENDING = 'Saving the Grid automation setting. It is sent again only while the bot is still busy with the previous operation.';
export const AUTOMATION_REQUEST_CHECKING = 'Checking the original Grid automation setting save. It is not sent again.';
export const AUTOMATION_REQUEST_UNCERTAIN = 'No response was received for the Grid automation setting save. Checking the original request; it is not sent again.';
export const AUTOMATION_REQUEST_NOT_FOUND = 'The server has not found the sent Grid automation setting save yet. This does not prove it will not arrive; it is not sent again. '
  + 'You can cancel the send: if the server has not accepted it yet, it will no longer be accepted. Cancelling does not undo a save that was already accepted — in that case we will show its result.';
export const AUTOMATION_REQUEST_LOOKUP_FAILED = 'Checking the Grid automation setting save is temporarily unavailable. It is not sent again; press “Check again”.';
export const AUTOMATION_REQUEST_SEALING = 'Cancelling the Grid automation setting send…';
export const AUTOMATION_REQUEST_SEAL_FAILED = 'Could not cancel the Grid automation setting send. It was not sent again; check or cancel once more.';
export const AUTOMATION_REQUEST_MISMATCH = 'The server returned a different Grid automation setting save. Automation changes for this coin are blocked; reload the page and check the card.';
export const AUTOMATION_REQUEST_UNREADABLE = 'The browser data of the previous Grid automation setting save cannot be read. Automation changes for this coin are blocked.';
export const AUTOMATION_REQUEST_CLEAR_FAILED = 'The Grid automation setting save result was received, but the browser did not allow its record to be removed. '
  + 'Automation changes for this coin are blocked: allow site data storage and reload the page.';
export const AUTOMATION_REQUEST_SUPERSEDED = 'the earlier Grid automation setting save is confirmed, but the setting has changed since. The current state is shown.';
export const AUTOMATION_REQUEST_APPLIED_UNVERIFIED = 'the original Grid automation setting save is confirmed by the server, but the current card state could not be refreshed. Check the setting after the card refreshes.';
export const AUTOMATION_REQUEST_REFUSED = 'the Grid automation setting was not saved:';
export const AUTOMATION_REQUEST_SEALED = 'the Grid automation setting send was cancelled: the server had not accepted it, the setting is unchanged.';

// Existing labels/wording of GridAutomationControls (unchanged texts).
const controlLabel = (control) => (control === 'shift' ? 'auto shift' : 'cell restoration');
export const automationRequestSentText = (op) => `Sent: ${controlLabel(op.control)} — ${op.enabled ? 'turn on' : 'turn off'}.`;
export const automationAppliedText = (symbol, control, enabled) => `${symbol}: Saved: ${controlLabel(control)} ${enabled ? 'enabled' : 'disabled'}.`;

const hasOwn = (value, key) => plainObject(value) && Object.prototype.hasOwnProperty.call(value, key);
export const automationControlExact = (control) => typeof control === 'string' && GRID_AUTOMATION_CONTROL_KEYS.includes(control);

// The complete strict-boolean controls map (both switches present; every value boolean); null otherwise.
export function strictAutomationControls(value) {
  if (!plainObject(value)) return null;
  if (!GRID_AUTOMATION_CONTROL_KEYS.every((key) => typeof value[key] === 'boolean')) return null;
  if (Object.values(value).some((item) => typeof item !== 'boolean')) return null;
  return Object.freeze({ ...value });
}

const sameControls = (a, b) => {
  const left = strictAutomationControls(a);
  const right = strictAutomationControls(b);
  if (!left || !right) return false;
  const keys = Object.keys(right);
  return Object.keys(left).length === keys.length && keys.every((key) => left[key] === right[key]);
};

export const automationRequestBody = (op) => ({
  symbol: op.symbol, control: op.control, enabled: op.enabled, cycleGeneration: op.cycleGeneration,
  revision: op.policyRevision, requestId: op.requestId, runId: op.runId,
});

// The controller hands its API getter result to put/get/seal. This module's controller returns a transport
// record (real API + the current send attempt + receipt hooks); a raw API (direct kind use) is accepted too.
const TRANSPORT = Symbol('gridAutomationRequestTransport');
const transportOf = (value) => (value && value[TRANSPORT] ? value : { api: value, attempt: null, saveOptions: undefined, receipt: null, receiptFor: null });

export const AUTOMATION_REQUEST_KIND = createSettingRequestKind({
  action: AUTOMATION_REQUEST_ACTION,
  storagePrefix: 'coinhelm.demo-automation-policy-requests.',
  revisionKey: 'automation_revision',
  extraKeys: ['control'],
  validExtra: (op) => automationControlExact(op.control),
  sameExtra: (a, b) => a.control === b.control,
  extraFrom: ({ control }) => ({ control }),
  // Requested control echoed exactly; a not-applied proof never carries applied values.
  proofExtra: (op, result) => hasOwn(result, 'control') && result.control === op.control
    && (result.disposition === 'APPLIED' || result.appliedControls == null),
  // APPLIED: the complete persisted map must contain the requested switch/value; the legacy keys (taken from the
  // original by the server) must agree exactly. Anything else is MISMATCH (blocked), never success.
  appliedExtra: (op, result) => {
    const applied = strictAutomationControls(result.appliedControls);
    if (!applied || applied[op.control] !== op.enabled) return null;
    if (result.automation_revision !== result.appliedRevision || !sameControls(result.automation_controls, applied)) return null;
    return { appliedControls: applied, appliedRevision: result.appliedRevision };
  },
  // Read-time current: both switches known and equal to the applied map (unknown = not current, never success).
  currentExtra: (current, applied) => sameControls(current.controls, applied.appliedControls),
  // A fresh row must deliver both switches as strict booleans; missing/malformed = UNKNOWN (never implicit OFF).
  rowKnown: (row) => Boolean(strictAutomationControls(row.automation_controls)),
  rowShows: (op, row, step) => String(row.status ?? '').trim().toUpperCase() === 'RUNNING'
    && row.automation_controls[op.control] === op.enabled
    && (!step?.appliedControls || sameControls(row.automation_controls, step.appliedControls)),
  put: async (wrapped, op, identity) => {
    const t = transportOf(wrapped);
    const body = automationRequestBody({ ...op, requestId: identity.requestId, runId: identity.runId });
    // With a send attempt: the existing busy-only helper (same UUID/body, latest predicate). Without one (direct
    // kind use): a single PUT, no retry.
    const result = t.attempt
      ? await saveGridAutomation(t.api, body, t.attempt.active, t.saveOptions)
      : await t.api.setGridAutomationControls(body);
    t.receipt?.(op, result, t.attempt ? t.attempt.origin : null);
    return result;
  },
  get: async (wrapped, requestId) => {
    const t = transportOf(wrapped);
    const result = await t.api.getGridAutomationRequest(requestId);
    t.receiptFor?.(requestId, result);
    return result;
  },
  seal: async (wrapped, requestId, body) => {
    const t = transportOf(wrapped);
    const result = await t.api.sealGridAutomationRequest(requestId, body);
    t.receiptFor?.(requestId, result);
    return result;
  },
  body: automationRequestBody,
  texts: {
    CONTEXT_BLOCKED: AUTOMATION_REQUEST_CONTEXT_BLOCKED, STORAGE_BLOCKED: AUTOMATION_REQUEST_STORAGE_BLOCKED,
    BUSY: AUTOMATION_REQUEST_BUSY, SENDING: AUTOMATION_REQUEST_SENDING, CHECKING: AUTOMATION_REQUEST_CHECKING,
    UNCERTAIN: AUTOMATION_REQUEST_UNCERTAIN, NOT_FOUND: AUTOMATION_REQUEST_NOT_FOUND, LOOKUP_FAILED: AUTOMATION_REQUEST_LOOKUP_FAILED,
    SEALING: AUTOMATION_REQUEST_SEALING, SEAL_FAILED: AUTOMATION_REQUEST_SEAL_FAILED, MISMATCH: AUTOMATION_REQUEST_MISMATCH,
    UNREADABLE: AUTOMATION_REQUEST_UNREADABLE, CLEAR_FAILED: AUTOMATION_REQUEST_CLEAR_FAILED,
    SUPERSEDED: AUTOMATION_REQUEST_SUPERSEDED, APPLIED_UNVERIFIED: AUTOMATION_REQUEST_APPLIED_UNVERIFIED,
    REFUSED: AUTOMATION_REQUEST_REFUSED, SEALED: AUTOMATION_REQUEST_SEALED,
  },
  sentText: automationRequestSentText,
  // Called by the shared core ONLY after the fresh Grid state returned by its refresh shows this original as the
  // current setting. The result is the ACTUAL proof-derived legacy shape (never fabricated controls/revision).
  appliedNotice: (op, step) => ({
    severity: 'success', text: automationAppliedText(op.symbol, op.control, op.enabled),
    result: { ok: true, automation_controls: { ...step.appliedControls }, automation_revision: step.appliedRevision },
  }),
});
const K = AUTOMATION_REQUEST_KIND;

export const automationRequestValid = (op) => K.valid(op);
export const sameAutomationIntent = (a, b) => K.same(a, b);
export const readAutomationRequests = (accountId, storage) => K.readAll(accountId, storage);
export const readAutomationRequest = (accountId, symbol, storage) => K.read(accountId, symbol, storage);
export const saveAutomationRequest = (op, storage) => K.save(op, storage);
export const clearAutomationRequest = (op, storage) => K.clear(op, storage);
export const prepareAutomationRequest = ({ accountId, row, control, enabled } = {}, requestId) => K.prepare({ accountId, row, enabled, control }, requestId);
export const automationRequestIdentity = (op) => K.identity(op);
export const automationProofStep = (op, result) => K.proofStep(op, result);
export const automationSnapshotState = (op, snapshot, step = null) => K.snapshotState(op, snapshot, step);
export const automationSnapshotForm = (op, snapshot) => K.snapshotForm(op, snapshot);

// Shared per-workspace controller for BOTH automation switches (one slot per account + coin).
// options: those of the shared core + `onReceipt(op, step)` (optional immediate projection of an exact current
// APPLIED proof) + `saveOptions` (optional { now, wait, limitMs } of the unchanged busy-only helper; tests only).
// submit(row, control, enabled, { active }) -> true-ish legacy result / false / null exactly like the shared core;
// `active()` is the caller's LATEST readiness predicate, re-evaluated before every busy-only retry together with
// this controller's mounted/account/view checks. Without `active` nothing is sent.
export function createGridAutomationRequests(options) {
  const { getApi, getAccountId, getContext, storage, onReceipt, saveOptions } = options;
  const contextOf = () => (typeof getContext === 'function' ? getContext() : getAccountId());
  let attached = false;
  let attempt = null; // set ONLY while the shared core synchronously starts this controller's PUT

  // Immediate projection of an exact, still-current APPLIED proof of THIS original (advisory UI only; never
  // affects the shared core's classification or result).
  const project = (op, result, origin) => {
    try {
      if (!attached || typeof onReceipt !== 'function' || getAccountId() !== op.accountId) return;
      if (origin != null && contextOf() !== origin) return;
      const step = K.proofStep(op, result);
      if (step.kind !== 'APPLIED' || step.current !== true) return;
      onReceipt(op, step);
    } catch { /* never changes the original's lifecycle */ }
  };
  // Lookup/seal answers carry only the UUID: project only for the original stored for this account/coin.
  const receiptFor = (requestId, result) => {
    try {
      if (!plainObject(result) || typeof result.symbol !== 'string') return;
      const stored = K.read(getAccountId(), result.symbol, storage);
      if (stored.state !== 'PENDING' || !sameSettingUuid(stored.op.requestId, requestId)) return;
      project(stored.op, result, null);
    } catch { /* never changes the original's lifecycle */ }
  };

  const controller = K.createController({
    ...options,
    getApi: () => ({ [TRANSPORT]: true, api: getApi(), attempt, saveOptions, receipt: project, receiptFor }),
  });
  const { attach, detach, submit } = controller;
  controller.attach = () => { attached = true; attach(); };
  controller.detach = () => { attached = false; detach(); };
  controller.submit = (row, control, enabled, { active } = {}) => {
    if (!automationControlExact(control) || typeof enabled !== 'boolean' || typeof active !== 'function') return Promise.resolve(false);
    const accountId = getAccountId();
    const origin = contextOf();
    attempt = {
      origin,
      active: () => {
        try { return attached && getAccountId() === accountId && contextOf() === origin && active() === true; } catch { return false; }
      },
    };
    try { return submit(row, enabled, { control }); } finally { attempt = null; }
  };
  return controller;
}
