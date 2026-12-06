// Binance Demo / Bybit Demo only: shared core of the durable original identity of one per-coin
// Grid SETTING save (configuration only — never an order, close, transfer or exchange action; a setting proof
// never confirms a native effect). Introduced by for auto-margin; now bound by every Demo per-coin
// setting identity (auto-margin: gridAutoMarginRequest.js; downside protection: gridDownsideRequest.js).
//
// A feature binds the core with `createSettingRequestKind(spec)` (action, storage prefix, extra bound values,
// API calls, texts, current-row reader). The core provides: exact intent validation, per-account+coin
// storage written and read back BEFORE the PUT, exact proof matching, fresh-state classification and the
// framework-free per-workspace controller. A lost response, ANY received HTTP error, a timeout or a failed
// lookup is never permission to send again and never, by itself, proof of refusal; the PUT is never resent
// (recovery = read-only lookup of the same UUID or an explicit user seal). Live never uses this module.

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SYMBOL = /^[A-Z0-9]{3,30}$/;
const COMMON_KEYS = ['accountId', 'symbol', 'requestId', 'runId', 'cycleGeneration', 'policyRevision', 'enabled'];

// Existing labels of the recovery actions (shared).
export const SETTING_REQUEST_CHECK_LABEL = 'Check again';
export const SETTING_REQUEST_SEAL_LABEL = 'Cancel send';
export const SETTING_REQUEST_STATES = Object.freeze(['SENDING', 'CHECKING', 'SEALING', 'UNCERTAIN', 'NOT_FOUND', 'LOOKUP_FAILED',
  'SEAL_FAILED', 'MISMATCH', 'CLEAR_FAILED', 'UNREADABLE']);
const ANNOUNCED = new Set(['UNCERTAIN', 'NOT_FOUND', 'LOOKUP_FAILED', 'SEAL_FAILED', 'MISMATCH', 'CLEAR_FAILED', 'UNREADABLE']);
const BUSY_STATES = ['SENDING', 'CHECKING', 'SEALING'];

export const plainObject = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const lower = (value) => String(value ?? '').toLowerCase();
export const sameSettingUuid = (a, b) => typeof a === 'string' && typeof b === 'string' && UUID.test(a) && lower(a) === lower(b);
const sameUuid = sameSettingUuid;

// Known terminal lifecycle only (the coin/run is history and leaves the working UI). ERROR, STOPPING and every
// other status are NOT treated as history here: receipt classification only, never worker behaviour.
const HISTORY_STATUSES = new Set(['STOPPED', 'STOPPED_BY_SL']);
const historyStatus = (status) => HISTORY_STATUSES.has(String(status ?? '').trim().toUpperCase());

// `storage` may be a Storage, a function returning one (evaluated inside the try, because a browser can
// throw on access) or omitted (globalThis.localStorage).
const resolveStorage = (storage) => {
  const target = typeof storage === 'function' ? storage() : (storage ?? globalThis.localStorage);
  if (!target || typeof target.getItem !== 'function' || typeof target.setItem !== 'function'
    || typeof target.removeItem !== 'function') throw new Error('storage unavailable');
  return target;
};

/**
 * spec: {
 *   action, storagePrefix, revisionKey (row field of the setting revision),
 *   extraKeys: [] (bound values beyond the common keys), validExtra(op), sameExtra(a, b), extraFrom(values),
 *   proofExtra(op, result) (exact bound values of a proof), appliedExtra(op, result) -> object | null (null = mismatch),
 *   currentExtra(current, applied) (read-time current shows the applied values), rowShows(op, row, step),
 *   rowKnown(row) (optional; false = the fresh row lacks a fact rowShows needs -> 'UNKNOWN', never success),
 *   put(api, op, identity), get(api, requestId), seal(api, requestId, body), body(op),
 *   texts: { CONTEXT_BLOCKED, STORAGE_BLOCKED, BUSY, SENDING, CHECKING, UNCERTAIN, NOT_FOUND, LOOKUP_FAILED, SEALING,
 *            SEAL_FAILED, MISMATCH, UNREADABLE, CLEAR_FAILED, SUPERSEDED, APPLIED_UNVERIFIED, REFUSED, SEALED },
 *   sentText(op), appliedNotice(op, step) -> { severity, text, result }
 * }
 */
export function createSettingRequestKind(spec) {
  const extraKeys = spec.extraKeys ?? [];
  const opKeys = [...COMMON_KEYS, ...extraKeys];
  const texts = spec.texts;
  // state -> [text, severity, check allowed, seal allowed, busy]
  const states = {
    SENDING: [texts.SENDING, 'info', false, false, true],
    CHECKING: [texts.CHECKING, 'info', false, false, true],
    SEALING: [texts.SEALING, 'info', false, false, true],
    UNCERTAIN: [texts.UNCERTAIN, 'warning', true, false, false],
    NOT_FOUND: [texts.NOT_FOUND, 'warning', true, true, false],
    LOOKUP_FAILED: [texts.LOOKUP_FAILED, 'warning', true, false, false],
    SEAL_FAILED: [texts.SEAL_FAILED, 'warning', true, true, false],
    MISMATCH: [texts.MISMATCH, 'error', true, false, false],
    CLEAR_FAILED: [texts.CLEAR_FAILED, 'warning', true, false, false],
    UNREADABLE: [texts.UNREADABLE, 'error', false, false, false],
  };

  function valid(op) {
    return Boolean(plainObject(op) && Object.keys(op).length === opKeys.length && opKeys.every((key) => key in op)
      && typeof op.accountId === 'string' && op.accountId
      && typeof op.symbol === 'string' && SYMBOL.test(op.symbol)
      && typeof op.requestId === 'string' && UUID.test(op.requestId)
      && typeof op.runId === 'string' && UUID.test(op.runId)
      && typeof op.cycleGeneration === 'string' && UUID.test(op.cycleGeneration)
      && Number.isSafeInteger(op.policyRevision) && op.policyRevision >= 0
      && typeof op.enabled === 'boolean'
      && (!spec.validExtra || spec.validExtra(op)));
  }

  // Same original intent: identity and every bound field (UUIDs case-insensitive; exact int/boolean/text).
  function same(a, b) {
    return Boolean(valid(a) && valid(b)
      && sameUuid(a.requestId, b.requestId) && a.accountId === b.accountId && a.symbol === b.symbol
      && sameUuid(a.runId, b.runId) && sameUuid(a.cycleGeneration, b.cycleGeneration)
      && a.policyRevision === b.policyRevision && a.enabled === b.enabled
      && (!spec.sameExtra || spec.sameExtra(a, b)));
  }

  const rawAll = (accountId, target) => {
    const raw = target.getItem(spec.storagePrefix + accountId);
    if (raw == null) return {};
    const saved = JSON.parse(raw);
    if (!plainObject(saved)) throw new Error('unreadable');
    return saved;
  };

  // All stored originals of one account: { state: 'OK', entries: { [symbol]: op }, unreadable: [symbols] }
  // | { state: 'UNREADABLE' } (whole record) | { state: 'UNAVAILABLE' } (storage not accessible).
  function readAll(accountId, storage) {
    let target;
    try { target = resolveStorage(storage); } catch { return { state: 'UNAVAILABLE', entries: {}, unreadable: [] }; }
    let all;
    try { all = rawAll(accountId, target); } catch { return { state: 'UNREADABLE', entries: {}, unreadable: [] }; }
    const entries = {};
    const unreadable = [];
    for (const [symbol, op] of Object.entries(all)) {
      if (valid(op) && op.accountId === accountId && op.symbol === symbol) entries[symbol] = op;
      else unreadable.push(symbol);
    }
    return { state: 'OK', entries, unreadable };
  }

  // { state: 'NONE' | 'PENDING' | 'UNREADABLE' | 'UNAVAILABLE', op }
  function read(accountId, symbol, storage) {
    const all = readAll(accountId, storage);
    if (all.state !== 'OK') return { state: all.state, op: null };
    if (all.entries[symbol]) return { state: 'PENDING', op: all.entries[symbol] };
    return { state: all.unreadable.includes(symbol) ? 'UNREADABLE' : 'NONE', op: null };
  }

  // Writes `op` ONLY into an empty slot (an identical intent is accepted unchanged). Never overwrites another
  // or unreadable record. Verified by reading it back.
  function save(op, storage) {
    try {
      if (!valid(op)) return false;
      const target = resolveStorage(storage);
      const all = rawAll(op.accountId, target);
      if (op.symbol in all) return same(all[op.symbol], op);
      target.setItem(spec.storagePrefix + op.accountId, JSON.stringify({ ...all, [op.symbol]: op }));
      const back = read(op.accountId, op.symbol, target);
      return back.state === 'PENDING' && JSON.stringify(back.op) === JSON.stringify(op);
    } catch { return false; }
  }

  // Removes ONLY this identity. true = this identity is (now) not stored (verified); false = storage error
  // (the caller keeps the original blocked). Another/newer record in the slot is never touched.
  function clear(op, storage) {
    try {
      const target = resolveStorage(storage);
      const all = rawAll(op.accountId, target);
      if (all[op.symbol]?.requestId === op.requestId) {
        delete all[op.symbol];
        if (Object.keys(all).length) target.setItem(spec.storagePrefix + op.accountId, JSON.stringify(all));
        else target.removeItem(spec.storagePrefix + op.accountId);
      }
      return rawAll(op.accountId, target)[op.symbol]?.requestId !== op.requestId;
    } catch { return false; }
  }

  // Builds the intent from the displayed row the user acted on; null = safe block (no coercion).
  function prepare({ accountId, row, enabled, ...values } = {}, requestId) {
    const op = {
      accountId: typeof accountId === 'string' ? accountId : '', symbol: row?.symbol, requestId,
      runId: row?.run_id, cycleGeneration: row?.cycle_generation, policyRevision: row?.[spec.revisionKey], enabled,
      ...(spec.extraFrom ? spec.extraFrom(values) : {}),
    };
    return valid(op) ? op : null;
  }

  const identity = (op) => ({ requestId: op.requestId, runId: op.runId });

  // Interprets a PUT/lookup/seal result for the stored original. Kinds: APPLIED (with `current` = the original
  // revision/values are still the coin's current setting at read time), REFUSED, SEALED, MISMATCH. Missing or
  // different metadata is MISMATCH (blocked), never success.
  function proofStep(op, result) {
    const mismatch = { kind: 'MISMATCH' };
    if (!valid(op) || !plainObject(result) || result.action !== spec.action) return mismatch;
    if (!sameUuid(result.requestId, op.requestId) || !sameUuid(result.runId, op.runId)
      || !sameUuid(result.cycleGeneration, op.cycleGeneration)
      || typeof result.accountId !== 'string' || lower(result.accountId) !== lower(op.accountId)
      || result.symbol !== op.symbol || result.policyRevision !== op.policyRevision
      || typeof result.enabled !== 'boolean' || result.enabled !== op.enabled
      || (spec.proofExtra && !spec.proofExtra(op, result))) return mismatch;
    const message = typeof result.refusal === 'string' ? result.refusal.trim() : '';
    if (result.disposition === 'APPLIED') {
      if (result.sealed !== false || result.appliedRevision !== op.policyRevision + 1) return mismatch;
      const applied = spec.appliedExtra ? spec.appliedExtra(op, result) : {};
      if (!applied) return mismatch;
      const c = result.current;
      const current = plainObject(c) && sameUuid(c.runId, op.runId) && sameUuid(c.cycleGeneration, op.cycleGeneration)
        && c.revision === result.appliedRevision && c.enabled === op.enabled
        && (!spec.currentExtra || spec.currentExtra(c, applied));
      return { kind: 'APPLIED', current, ...applied };
    }
    if (result.disposition === 'REFUSED' && result.sealed === false && result.appliedRevision == null && message) {
      return { kind: 'REFUSED', message };
    }
    if (result.disposition === 'SEALED' && result.sealed === true && result.appliedRevision == null) {
      return { kind: 'SEALED', message };
    }
    return mismatch;
  }

  const snapshotRow = (op, symbols) => symbols.find((item) => plainObject(item) && item.symbol === op.symbol
    && sameUuid(String(item.run_id ?? ''), op.runId));
  const snapshotRunEnded = (op, snapshot) => {
    const run = snapshot?.state?.run;
    return plainObject(run) && sameUuid(String(run.id ?? ''), op.runId) && historyStatus(run.status);
  };

  // Reads the fresh Grid state RETURNED by the refresh itself (never React state): 'CURRENT' = the same run/coin
  // row shows exactly this original (same cycle generation, revision = base + 1, same values per rowShows) in a
  // working lifecycle; 'HISTORY' = same run/coin/generation but the coin/run is known terminal; 'SUPERSEDED' =
  // the fresh state shows something else; 'UNKNOWN' = no fresh state (refresh failed or was superseded).
  function snapshotState(op, snapshot, step = null) {
    const symbols = snapshot?.state?.symbols;
    if (!valid(op) || !Array.isArray(symbols)) return 'UNKNOWN';
    const row = snapshotRow(op, symbols);
    if (!row || !sameUuid(String(row.cycle_generation ?? ''), op.cycleGeneration)) return 'SUPERSEDED';
    if (historyStatus(row.status) || snapshotRunEnded(op, snapshot)) return 'HISTORY';
    if (row[spec.revisionKey] !== op.policyRevision + 1) return 'SUPERSEDED';
    // Optional spec.rowKnown(row): the fresh row actually carries the facts rowShows compares. Absent = every row
    // is known (unchanged behaviour). A row without them is neither confirmation nor proof of a change: UNKNOWN.
    if (spec.rowKnown && !spec.rowKnown(row)) return 'UNKNOWN';
    if (!spec.rowShows(op, row, step)) return 'SUPERSEDED';
    return 'CURRENT';
  }

  // For a proved NOT-saved original (REFUSED / SEALED): 'SAME' = the fresh state still shows the same
  // run/coin/cycle generation in a working lifecycle; 'OTHER' = new generation, other run, coin gone or
  // terminal; 'UNKNOWN' = no fresh state.
  function snapshotForm(op, snapshot) {
    const symbols = snapshot?.state?.symbols;
    if (!valid(op) || !Array.isArray(symbols)) return 'UNKNOWN';
    const row = snapshotRow(op, symbols);
    if (!row || !sameUuid(String(row.cycle_generation ?? ''), op.cycleGeneration)) return 'OTHER';
    return historyStatus(row.status) || snapshotRunEnded(op, snapshot) ? 'OTHER' : 'SAME';
  }

  const kind = {
    spec, texts, states, valid, same, readAll, read, save, clear, prepare, identity, body: spec.body, proofStep,
    lookupFailure: settingLookupFailure, snapshotState, snapshotForm,
  };
  kind.createController = (options) => createGridSettingRequests(kind, options);
  return kind;
}

export const settingLookupFailure = (error) => (error?.status === 404 ? 'NOT_FOUND' : 'LOOKUP_FAILED');

// Framework-free controller shared by every caller of the Grid workspace for ONE setting kind.
// options: getApi(), getAccountId(), getContext() (optional opaque view key: account + trading mode),
// storage, randomUUID(), refresh() -> Promise<fresh Grid state | null>, notice({severity,text}), onChange().
// Return value of submit/check/seal: true = this save is proved AND the fresh state returned by refresh() shows
// it as the current setting in the unchanged view; false = not sent, or proved not saved while the fresh state
// still shows the same run/coin/cycle generation in the unchanged view; null = unresolved (kept and blocked),
// proved but superseded/historical/different applied value, current state not confirmed, or view changed.
// The view context (getContext) is captured when the send/read STARTS (origin); a reply that arrives after the
// view changed never refreshes, announces or returns a result into the new view.
export function createGridSettingRequests(kind, options) {
  const { getApi, getAccountId, getContext, storage, randomUUID, refresh, notice, onChange } = options;
  const { spec, texts, states } = kind;
  const contextOf = () => (typeof getContext === 'function' ? getContext() : getAccountId());
  const entries = new Map(); // `${accountId}\n${symbol}` -> { op | null, state, origin }
  const unreadableAccounts = new Set();
  const lookups = new Map(); // requestId -> { promise, origin } (one read in flight per original)
  let attached = false;
  const key = (accountId, symbol) => `${accountId}\n${symbol}`;
  const emit = () => { if (attached) onChange?.(); };
  const here = (accountId) => attached && getAccountId() === accountId;
  // `origin` = view context captured at send/read start; null = no origin known (account check only).
  const inView = (accountId, origin) => here(accountId) && (origin == null || contextOf() === origin);
  const say = (accountId, payload, origin = null) => { if (inView(accountId, origin)) notice?.(payload); };

  const setState = (op, state, symbol = op?.symbol, accountId = op?.accountId, origin = null) => {
    const k = key(accountId, symbol);
    const entry = entries.get(k);
    if (op && entry?.op && entry.op.requestId !== op.requestId) return; // never touch another original
    const own = origin ?? (entry?.op && op && entry.op.requestId === op.requestId ? entry.origin ?? null : null);
    entries.set(k, { op: op || null, state, origin: own });
    emit();
    if (ANNOUNCED.has(state)) say(accountId, { severity: states[state][1] === 'error' ? 'error' : 'warning', text: `${symbol}: ${states[state][0]}` }, own);
  };
  const mark = (op, state, origin) => setState(op, state, op.symbol, op.accountId, origin);

  async function settle(op, step, origin) {
    if (!kind.clear(op, storage)) { mark(op, 'CLEAR_FAILED', origin); return null; }
    const k = key(op.accountId, op.symbol);
    if (entries.get(k)?.op?.requestId === op.requestId) { entries.delete(k); emit(); }
    // Proof stored-resolved. The view already changed BEFORE the reply: nothing refreshed/announced/returned.
    if (!inView(op.accountId, origin)) return null;
    let snapshot = null;
    // The page keeps its own explicit state error; a failed/superseded refresh is simply "not confirmed".
    try { snapshot = await refresh?.(); } catch { snapshot = null; }
    // Changed while awaiting the refresh: the record is released, nothing is claimed there.
    if (!inView(op.accountId, origin)) return null;
    if (step.kind === 'APPLIED') {
      // Success only when the fresh state returned by this refresh still shows exactly this original in a
      // working lifecycle. A known terminal coin/run is history: historical receipt only, never "current".
      const shown = kind.snapshotState(op, snapshot, step);
      if (shown === 'UNKNOWN' || shown === 'HISTORY') {
        say(op.accountId, { severity: 'info', text: `${op.symbol}: ${texts.APPLIED_UNVERIFIED}` }, origin);
        return null;
      }
      if (step.current && shown === 'CURRENT') {
        const done = spec.appliedNotice(op, step);
        say(op.accountId, { severity: done.severity, text: done.text }, origin);
        return done.result;
      }
      say(op.accountId, { severity: 'info', text: `${op.symbol}: ${texts.SUPERSEDED}` }, origin);
      return null;
    }
    // Proved NOT saved. A definite failure (false / error) only for the same form; otherwise historical info.
    const sameForm = kind.snapshotForm(op, snapshot) === 'SAME';
    if (step.kind === 'REFUSED') {
      say(op.accountId, { severity: sameForm ? 'error' : 'info', text: `${op.symbol}: ${texts.REFUSED} ${step.message}` }, origin);
      return sameForm ? false : null;
    }
    say(op.accountId, { severity: 'info', text: `${op.symbol}: ${texts.SEALED}` }, origin);
    return sameForm ? false : null;
  }

  // Read-only lookup of the same original. Runs only under its own account AND the view it started in.
  function lookup(op, origin = contextOf()) {
    if (!inView(op.accountId, origin)) return Promise.resolve(null);
    const running = lookups.get(op.requestId);
    if (running) return running.origin === origin ? running.promise : running.promise.then(() => null);
    const run = (async () => {
      mark(op, 'CHECKING', origin);
      let result;
      try { result = await spec.get(getApi(), op.requestId); }
      catch (error) { mark(op, kind.lookupFailure(error), origin); return null; }
      const step = kind.proofStep(op, result);
      if (step.kind === 'MISMATCH') { mark(op, 'MISMATCH', origin); return null; }
      return settle(op, step, origin);
    })();
    const tracked = run.finally(() => { if (lookups.get(op.requestId)?.promise === tracked) lookups.delete(op.requestId); });
    lookups.set(op.requestId, { promise: tracked, origin });
    return tracked;
  }

  const controller = {
    attach() { attached = true; },
    detach() { attached = false; },
    // Restores every stored original of this account (reload/remount/account switch back) and reads each one
    // read-only. Never sends a PUT.
    restore(accountId) {
      const all = kind.readAll(accountId, storage);
      if (all.state === 'UNREADABLE') { unreadableAccounts.add(accountId); emit(); return; }
      unreadableAccounts.delete(accountId);
      if (all.state !== 'OK') return; // storage not accessible: a new save is refused before sending
      for (const symbol of all.unreadable) setState(null, 'UNREADABLE', symbol, accountId);
      for (const op of Object.values(all.entries)) {
        const entry = entries.get(key(accountId, op.symbol));
        if (entry?.op?.requestId === op.requestId && BUSY_STATES.includes(entry.state)) continue;
        if (!entry || entry.op?.requestId !== op.requestId) entries.set(key(accountId, op.symbol), { op, state: 'UNCERTAIN' });
        lookup(op);
      }
      emit();
    },
    blocked(accountId, symbol) {
      return unreadableAccounts.has(accountId) || entries.has(key(accountId, symbol));
    },
    view(accountId, symbol) {
      if (unreadableAccounts.has(accountId)) {
        return { state: 'UNREADABLE', requestId: null, text: texts.UNREADABLE, severity: 'error', canCheck: false, canSeal: false, busy: false };
      }
      const entry = entries.get(key(accountId, symbol));
      if (!entry) return null;
      const [text, severity, check, seal, busy] = states[entry.state];
      return { state: entry.state, requestId: entry.op?.requestId ?? null,
        text: entry.op ? `${text} ${spec.sentText(entry.op)}` : text,
        severity, canCheck: check && Boolean(entry.op), canSeal: seal && Boolean(entry.op), busy };
    },
    // Explicit user action: read-only lookup of the same original. Never sends a PUT.
    check(symbol) {
      const accountId = getAccountId();
      const entry = entries.get(key(accountId, symbol));
      if (!entry?.op || states[entry.state][4]) return Promise.resolve(null);
      return lookup(entry.op);
    },
    // Explicit user action after "not found": binds the never-admitted identity to a SEALED tombstone, or
    // returns the original if the server has it (an applied setting is not cancelled or reverted).
    async seal(symbol) {
      const accountId = getAccountId();
      const entry = entries.get(key(accountId, symbol));
      if (!entry?.op || !states[entry.state][3]) return null;
      const op = entry.op;
      const origin = contextOf(); // view of the explicit user action
      mark(op, 'SEALING', origin);
      let result;
      try { result = await spec.seal(getApi(), op.requestId, kind.body(op)); }
      catch { mark(op, 'SEAL_FAILED', origin); return null; }
      const step = kind.proofStep(op, result);
      if (step.kind === 'MISMATCH') { mark(op, 'MISMATCH', origin); return null; }
      return settle(op, step, origin);
    },
    // One explicit save. Re-checks the latest controller/storage state synchronously before anything is sent.
    // `values` = the feature's extra bound values (e.g. { profitBufferPct }).
    async submit(row, enabled, values = {}) {
      const accountId = getAccountId();
      const origin = contextOf(); // view of the explicit user action, captured before anything is sent
      const symbol = row?.symbol;
      if (controller.blocked(accountId, symbol)) {
        say(accountId, { severity: 'warning', text: `${symbol}: ${texts.BUSY}` });
        return false;
      }
      const stored = kind.read(accountId, symbol, storage);
      if (stored.state === 'PENDING') { // e.g. written by another tab: adopt, read-only, never resend
        entries.set(key(accountId, symbol), { op: stored.op, state: 'UNCERTAIN' }); emit();
        say(accountId, { severity: 'warning', text: `${symbol}: ${texts.BUSY}` });
        lookup(stored.op);
        return false;
      }
      if (stored.state === 'UNREADABLE') { setState(null, 'UNREADABLE', symbol, accountId); return false; }
      if (stored.state !== 'NONE') { say(accountId, { severity: 'error', text: `${symbol}: ${texts.STORAGE_BLOCKED}` }); return false; }
      let requestId = '';
      try { requestId = randomUUID(); } catch { requestId = ''; }
      const op = kind.prepare({ ...values, accountId, row, enabled }, requestId);
      if (!op) { say(accountId, { severity: 'warning', text: `${symbol}: ${texts.CONTEXT_BLOCKED}` }); return false; }
      if (!kind.save(op, storage)) { say(accountId, { severity: 'error', text: `${symbol}: ${texts.STORAGE_BLOCKED}` }); return false; }
      entries.set(key(accountId, symbol), { op, state: 'SENDING', origin }); // synchronous: a second event is blocked
      emit();
      let result;
      try {
        result = await spec.put(getApi(), op, kind.identity(op));
      } catch {
        // View changed meanwhile: kept stored and blocked, nothing read/announced there; restore() reads it
        // read-only when this Demo view is shown again.
        mark(op, 'UNCERTAIN', origin);
        return lookup(op, origin);
      }
      const step = kind.proofStep(op, result);
      if (step.kind !== 'APPLIED') { mark(op, 'UNCERTAIN', origin); return lookup(op, origin); } // 2xx without exact proof
      return settle(op, step, origin);
    },
  };
  return controller;
}
