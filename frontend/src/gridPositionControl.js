const positiveExchangeValue = (value) => {
  if (value == null || value === '') return '';
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? String(value) : '';
};

export function positionProtectionSnapshot(position = {}) {
  return {
    takeProfit: positiveExchangeValue(position.takeProfit),
    takeProfitExecution: position.takeProfitExecution || '',
    stopLoss: positiveExchangeValue(position.stopLoss),
    markPrice: positiveExchangeValue(position.markPrice),
    liquidationPrice: positiveExchangeValue(position.liquidationPrice),
  };
}

export function positionMarginSnapshot(position = {}) {
  const isolated = position.marginMode === 'ISOLATED_MARGIN';
  const allocated = isolated ? positiveExchangeValue(position.allocatedMargin) : '';
  const required = positiveExchangeValue(position.initialMargin);
  return {
    mode: position.marginMode || '',
    isolated,
    allocated,
    source: position.allocatedMarginSource || '',
    required,
    asset: String(position.marginAsset || 'USDT'),
  };
}

// (comma or dot as the decimal separator mean the same value).
// Plain decimal syntax of the Demo text margin field: digits with an optional dot fraction (leading
// ".5" and trailing "1." allowed, like the former number input) and an optional exponent. No sign,
// grouping, hex/binary/octal prefixes, Infinity or whitespace inside. ASCII digits only.
const GRID_DECIMAL_SYNTAX = /^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;

// canonical edit value of a decimal text field. Exactly one comma and no dot => the comma
// is the decimal separator and becomes a dot ("1,5" → "1.5", ",5" → ".5"). Anything else (dot form,
// several commas, comma plus dot such as "1,234.5", garbage) is returned unchanged, so strict
// validation rejects ambiguous spellings instead of guessing grouping. No rounding, no trimming.
export function gridDecimalInput(value) {
  const text = String(value ?? '');
  const commas = text.split(',').length - 1;
  return commas === 1 && !text.includes('.') ? text.replace(',', '.') : text;
}

// Optional 2nd argument `{ decimalSyntax: true }` (ordinary LONG Demo text margin field):
// the trimmed value must also match GRID_DECIMAL_SYNTAX, so spellings that Number() accepts but a
// number input never produced (0x10, 0b10, Infinity, ...) and anything with a comma stay blocked.
// Existing 1-argument callers keep their previous result. Same message; finite > 0 rule unchanged.
export function gridMarginAmountError(value, options) {
  if (value == null || String(value).trim() === '') return 'Please enter an amount greater than 0 USDT.';
  if (options?.decimalSyntax && !GRID_DECIMAL_SYNTAX.test(String(value).trim())) return 'Please enter an amount greater than 0 USDT.';
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? '' : 'Please enter an amount greater than 0 USDT.';
}

export function gridFirstEntryPrice(row = {}) {
  const activated = Array.isArray(row.orders) && row.orders.some(
    (order) => order?.role === 'CELL_BUY' || order?.role === 'CELL_SELL',
  );
  const restored = row.restoration_state;
  const sameCycle = restored && (!row.cycle_generation || String(restored.generation) === String(row.cycle_generation));
  const firstEntryPrice = Number((sameCycle ? restored.cycleEntryPrice : null) ?? row.center_price);
  return activated && Number.isFinite(firstEntryPrice) && firstEntryPrice > 0
    ? firstEntryPrice
    : null;
}

export function gridFirstEntryPriceMovePct(row = {}, position = {}) {
  const firstEntryPrice = gridFirstEntryPrice(row);
  if (position.markPrice == null || String(position.markPrice).trim() === '') return null;
  const markPrice = Number(position.markPrice);
  if (firstEntryPrice == null || !Number.isFinite(markPrice) || markPrice <= 0) {
    return null;
  }
  return ((markPrice - firstEntryPrice) / firstEntryPrice) * 100;
}

const sameNumericValue = (left, right) => {
  if (String(left ?? '').trim() === '' && String(right ?? '').trim() === '') return true;
  const leftNumber = Number(left);
  const rightNumber = Number(right);
  return Number.isFinite(leftNumber) && Number.isFinite(rightNumber) && leftNumber === rightNumber;
};

export function gridProtectionChangeSet({
  currentTakeProfit = '', currentStopLoss = '', takeProfit = '', stopLoss = '',
} = {}) {
  const changes = {};
  const nextTakeProfit = String(takeProfit ?? '').trim();
  const nextStopLoss = String(stopLoss ?? '').trim();

  if (!sameNumericValue(nextTakeProfit, currentTakeProfit)) {
    const value = Number(nextTakeProfit);
    if (nextTakeProfit === '' || !Number.isFinite(value) || value <= 0) {
      return { changes: {}, error: 'The new TP must be greater than 0.' };
    }
    changes.takeProfit = nextTakeProfit;
  }

  if (!sameNumericValue(nextStopLoss, currentStopLoss)) {
    const value = Number(nextStopLoss);
    if (nextStopLoss === '' || !Number.isFinite(value) || value < 0) {
      return { changes: {}, error: 'The new SL must be greater than 0, or 0 for complete removal.' };
    }
    changes.stopLoss = nextStopLoss;
  }

  if (!Object.keys(changes).length) {
    return { changes: {}, error: 'TP and SL have not changed. Specify the new TP or SL level.' };
  }
  return { changes, error: '' };
}

export function gridPositionState(size) {
  if (typeof size !== 'number' && (typeof size !== 'string' || !size.trim())) return 'UNKNOWN';
  const quantity = Number(size);
  if (!Number.isFinite(quantity) || quantity < 0) return 'UNKNOWN';
  return quantity === 0 ? 'FLAT' : 'OPEN';
}

// Demo UI admission for editing TP/SL of an ordinary LONG coin. Editing requires a
// confirmed OPEN position owned by this Grid (`positionState` from GridWorkspace.symbolPositionState).
// No TP/SL value, pricing, default or execution is decided here. Non-Demo returns '' (legacy unchanged).
export const GRID_PROTECTION_POSITION_FLAT =
  'The Grid position on the exchange is closed (size 0). TP/SL cannot be changed: there is no open position.';
export const GRID_PROTECTION_POSITION_UNCONFIRMED =
  'The open Grid position is not confirmed by exchange data. TP/SL cannot be changed until positions load successfully.';

// Design choice "open read-only with an explanation": the outer settings gear
// still opens the protection window, but in Demo every mutable setting in it is read-only until the
// exchange confirms an OPEN position and no operation lock is active. One common window-level text.
export const GRID_PROTECTION_SETTINGS_READ_ONLY =
  'This window is view-only. Protection and automation settings can be changed once the exchange confirms an open Grid position and the current Grid operation has finished.';

// Demo only: read-only while the guard has a position reason or the operation lock. Live: never.
export function gridProtectionSettingsReadOnly(guard) {
  return Boolean(guard?.demo && (guard.reason || guard.blocked));
}

export function gridProtectionEditReason(tradingMode, positionState) {
  if (tradingMode !== 'DEMO' || positionState === 'OPEN') return '';
  return positionState === 'FLAT' ? GRID_PROTECTION_POSITION_FLAT : GRID_PROTECTION_POSITION_UNCONFIRMED;
}

// per-editor availability context. A new `epoch` starts whenever the Demo owner account,
// coin, run, cycle or confirmed position state changes (including UNKNOWN → OPEN recovery), so a
// preview/quote made in an older context is never shown, confirmed or applied. `blocked` (Demo only)
// is the existing general operation lock of the editor (disabled / settingsDisabled); entering or
// leaving it is also a new context, so a quote begun before BUSY cannot be applied after BUSY → OPEN.
// `reason` stays the position reason only; `blocked` is reported separately (no new message).
// Non-Demo: one fixed context (epoch 0, never blocked here) forever, i.e. legacy behaviour.
export function gridProtectionGuardStep(previous, {
  tradingMode, accountId, symbol, runId, cycleGeneration, positionState, blocked = false,
} = {}) {
  if (tradingMode !== 'DEMO') {
    return previous && !previous.demo ? previous : { demo: false, key: '', epoch: 0, reason: '', blocked: false };
  }
  const isBlocked = Boolean(blocked);
  const key = JSON.stringify([accountId ?? null, symbol ?? null, runId ?? null, cycleGeneration ?? null, positionState ?? null, isBlocked]);
  if (previous?.demo && previous.key === key) return previous;
  return {
    demo: true, key, epoch: (previous?.epoch ?? 0) + 1, reason: gridProtectionEditReason(tradingMode, positionState), blocked: isBlocked,
  };
}

// (ordinary LONG Demo margin window only; UI admission, nothing is sent or computed here).
// Native margin mode of the position as delivered by the dashboard builder (`position.marginMode`).
// Only the exact value 'ISOLATED_MARGIN' is a confirmed Isolated position. 'REGULAR_MARGIN' is Cross,
// 'PORTFOLIO_MARGIN' is Portfolio margin; anything else ('' / missing / null / an unrecognised value)
// is UNKNOWN — never treated as Isolated.
export function gridMarginModeKind(marginMode) {
  if (marginMode === 'ISOLATED_MARGIN') return 'ISOLATED';
  if (marginMode === 'REGULAR_MARGIN') return 'CROSS';
  if (marginMode === 'PORTFOLIO_MARGIN') return 'PORTFOLIO';
  return 'UNKNOWN';
}

// margin availability context = the protection context (its epoch: account, coin,
// run, cycle, position state, operation lock) PLUS the native margin mode kind. A new `epoch` starts
// whenever either changes (also Isolated → Cross → Isolated or unknown → Isolated), so a margin quote,
// confirmation or child return estimate of an older context stays stale. The epoch is monotonic per
// editor instance (it continues across a non-Demo interval instead of restarting). Separate from the
// protection guard on purpose: TP/SL, auto-margin, downside, BUY streak and automation do not depend
// on the margin mode. Non-Demo: one fixed object (legacy; never consulted on that path).
export function gridMarginGuardStep(previous, protectionGuard, marginMode) {
  if (!protectionGuard?.demo) {
    return previous && !previous.demo ? previous : { demo: false, key: '', epoch: previous?.epoch ?? 0, modeKind: '' };
  }
  const modeKind = gridMarginModeKind(marginMode);
  const key = JSON.stringify([protectionGuard.epoch, modeKind]);
  if (previous?.demo && previous.key === key) return previous;
  return { demo: true, key, epoch: (previous?.epoch ?? 0) + 1, modeKind };
}

// (Demo quote lifecycle of both PositionControls quote modes — TP/SL and MARGIN; UI
// admission only): a quote may be shown, confirmed or applied only while it is the exact result
// object accepted for the CURRENT draft revision and the LATEST quote request. Every explicit draft
// edit (TP/SL, margin amount) / editor open / close / mode switch / command completion bumps the draft
// revision and every Check/Calculate bumps the request sequence, so a late result of an older draft
// or request (including ABA 120 → 121 → 120 or 10 → 11 → 10) and a callback captured by an older
// render (closing over an older quote) are refused. `accepted` = { quote, draftRevision, requestSeq }
// recorded when the result was accepted. Name kept for existing callers/tests.
// Nothing here is sent to the exchange or added to any payload.
export function gridProtectionQuoteAdmitted(accepted, quote, draftRevision, requestSeq) {
  return Boolean(quote && accepted && accepted.quote === quote
    && accepted.draftRevision === draftRevision && accepted.requestSeq === requestSeq);
}

// (ordinary LONG Demo final confirmations only; UI bookkeeping, nothing is sent, stored or added to
// any payload): one in-memory engine per dialog owner (PositionControls MARGIN/TP-SL final confirmation and the
// guarded GridMarginReturn final confirmation). Only the CURRENT explicitly opened session may submit, and only
// once. `context` is an array of the values the consent was given for (compared element-wise with Object.is);
// any difference revokes the session and it is never resurrected, even if the same values return later (ABA).
//  - open(context): while a session of the SAME context is open, returns its id (a duplicate open keeps the
//    current consent); otherwise starts a NEW session with a new id (ids are never reused).
//  - sync(context): revokes the open session if the context differs; returns the open id or 0.
//  - claim(id, context): true once for the open session with this id and the same context; it is closed
//    synchronously before the caller runs its existing operation. A claim with the open id but another
//    context revokes it. Any other id (older/cancelled/claimed session) changes nothing.
//  - cancel(id): closes only the open session with this id (an older Cancel never closes a newer session).
//  - revoke(): closes any open session (dialog closed by the owner, context change, unmount).
export function gridConfirmationSessions() {
  let seq = 0;
  let session = null;
  const snapshot = (context) => (Array.isArray(context) ? context.slice() : []);
  const same = (left, right) => left.length === right.length && left.every((value, index) => Object.is(value, right[index]));
  return {
    open(context) {
      const next = snapshot(context);
      if (session && same(session.context, next)) return session.id;
      seq += 1;
      session = { id: seq, context: next };
      return session.id;
    },
    sync(context) {
      if (session && !same(session.context, snapshot(context))) session = null;
      return session ? session.id : 0;
    },
    current: () => (session ? session.id : 0),
    claim(id, context) {
      if (!session || !id || session.id !== id) return false;
      const valid = same(session.context, snapshot(context));
      session = null;
      return valid;
    },
    cancel(id) {
      if (!session || !id || session.id !== id) return false;
      session = null;
      return true;
    },
    revoke() { session = null; },
  };
}

export const GRID_STATE_UNCONFIRMED_STOP_REASON =
  'Grid state was not refreshed. Stopping is unavailable until the current status loads successfully. Click “Retry”.';

// Demo UI admission only; native execution and legacy Live behavior stay unchanged.
// Optional 4th argument `{ stateError }`: the last current Grid state read failed (retained
// until a successful response). Retained run/position data is then not current, so it is
// checked first and cannot be overridden by other retained fields. Existing 3-argument
// callers keep their previous result.
export function gridStopPositionReason(tradingMode, positionState, run, options) {
  if (tradingMode === 'DEMO' && options?.stateError) return GRID_STATE_UNCONFIRMED_STOP_REASON;
  if (tradingMode === 'DEMO' && (run?.status === 'STOPPING' || run?.stop_requested)) {
    return 'Management is temporarily unavailable: wait for the current grid operation to complete.';
  }
  return tradingMode === 'DEMO' && !['OPEN', 'FLAT'].includes(positionState)
    ? 'The position size is unconfirmed. Stop is unavailable until exchange data is confirmed.' : '';
}
