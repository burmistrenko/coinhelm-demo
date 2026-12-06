// navigation from the Demo KEEP confirmation to the existing per-coin TP/SL editor.
// UI disclosure/navigation only: no TP/SL values, defaults, pricing or execution are decided here.
// Ordinary LONG Grid, Binance Demo / Bybit Demo. Live callers receive `null` and stay unchanged.
import { gridKeepConfirmationReason } from './gridKeepConfirmation.js';
import { gridPositionState, positionProtectionSnapshot } from './gridPositionControl.js';
import { gridPositionForSymbol, isTerminalGridStatus } from './gridStatus.js';

export const KEEP_PROTECTION_STATE_STALE = 'Grid state was not refreshed. TP/SL settings are unavailable from this window until a successful load.';
export const KEEP_PROTECTION_POSITION_UNCONFIRMED = 'The exchange position is not confirmed. TP/SL settings are unavailable from this window.';
export const KEEP_PROTECTION_TARGET_HIDDEN = 'The coin card is not displayed right now. TP/SL settings are unavailable from this window.';
export const KEEP_PROTECTION_RETURN_LOAD_FAILED = 'Could not refresh Grid and position data. Open “Keep position” again.';
export const KEEP_PROTECTION_RETURN_POSITION = 'The open position is no longer confirmed. Open “Keep position” again.';
// The editor may already have sent an explicitly confirmed change before the card disappeared:
// do not claim that nothing was sent, and do not claim it succeeded.
export const KEEP_PROTECTION_TARGET_GONE = 'TP/SL settings closed: the coin is no longer shown as active. The result of the TP/SL change is not confirmed here — check the current position state and the journal.';
export const KEEP_PROTECTION_EDITOR_BUSY = 'TP/SL settings are unavailable right now: wait for the current position change to finish.';
// Ordinary LONG Demo disclosure: no claim about how/where TP/SL are executed (that is defined by the
// existing contract and native execution, unchanged here) and no promise that a later save succeeds.
export const KEEP_PROTECTION_DESCRIPTION = 'Protection settings are not changed at this step. Changing the levels requires a separate confirmation in the editor.';

// Same sources and format as WorkingCoinFacts "Protection": TP = row.take_profit_price, SL = the
// exchange position snapshot. Missing/zero values are shown as «—», never as a price.
export function gridKeepProtectionDisclosure(row, position, formatPrice) {
  if (!row || !position) return null;
  const takeProfit = Number(row.take_profit_price) > 0 ? formatPrice(row.take_profit_price) : '';
  const stopLoss = positionProtectionSnapshot(position).stopLoss;
  return {
    hasTp: Boolean(takeProfit),
    tp: takeProfit ? `${takeProfit} USDT` : '—',
    sl: stopLoss ? `${formatPrice(stopLoss)} USDT` : '—',
    description: KEEP_PROTECTION_DESCRIPTION,
  };
}

// Same rule as GridWorkspace.symbolPositionState, for a freshly loaded positions list.
export function gridKeepPositionState(row, positions) {
  if (!row || !Array.isArray(positions) || isTerminalGridStatus(row.status)) return 'UNKNOWN';
  const position = gridPositionForSymbol(row, positions);
  if (position) return gridPositionState(position.size);
  return positions.some((item) => item.symbol === row.symbol) ? 'UNKNOWN' : 'FLAT';
}

// null: not applicable (Live, other dialogs). '': shortcut available. Text: blocked with reason.
export function gridKeepProtectionEditReason({
  tradingMode, confirmation, keepConfirmationReason, stateError, positionsUnconfirmed, positionState, targetVisible,
}) {
  if (tradingMode !== 'DEMO' || confirmation?.kind !== 'KEEP') return null;
  if (keepConfirmationReason) return keepConfirmationReason;
  if (stateError) return KEEP_PROTECTION_STATE_STALE;
  if (positionsUnconfirmed || positionState !== 'OPEN') return KEEP_PROTECTION_POSITION_UNCONFIRMED;
  if (!targetVisible) return KEEP_PROTECTION_TARGET_HIDDEN;
  return '';
}

// The handoff remembers only the identity to re-check; it is not an authorization to submit KEEP.
export function gridKeepProtectionHandoff({ tradingMode, accountId, confirmation, reason, id }) {
  if (tradingMode !== 'DEMO' || confirmation?.kind !== 'KEEP' || reason !== '' || !accountId || !id) return null;
  return {
    id, accountId, symbol: confirmation.symbol, confirmedRunId: confirmation.confirmedRunId,
    cycleGeneration: confirmation.cycleGeneration, policyRevision: confirmation.policyRevision,
  };
}

// Decide what happens after the editor closed. `grid` / `positions` must be freshly loaded.
// { confirmation } — reopen KEEP with a newly captured proof; { reason } — explain, do not reopen;
// { silent: true } — another operation owns the UI now, do nothing.
export function gridKeepProtectionReturn({ tradingMode, accountId, handoff, grid, positions, gate }) {
  if (!handoff || tradingMode !== 'DEMO' || handoff.accountId !== accountId) return { silent: true };
  if (gate?.otherOperationOpen) return { silent: true };
  if (!grid || !Array.isArray(positions)) return { reason: KEEP_PROTECTION_RETURN_LOAD_FAILED };
  const original = {
    kind: 'KEEP', symbol: handoff.symbol, confirmedRunId: handoff.confirmedRunId,
    cycleGeneration: handoff.cycleGeneration, policyRevision: handoff.policyRevision,
  };
  const reason = gridKeepConfirmationReason({ tradingMode, confirmation: original, data: grid, blocked: Boolean(gate?.blocked) });
  if (reason) return { reason };
  const row = grid.state.symbols.find((item) => item.symbol === handoff.symbol);
  if (gridKeepPositionState(row, positions) !== 'OPEN') return { reason: KEEP_PROTECTION_RETURN_POSITION };
  // `focusEditProtection` is presentation-only (return keyboard focus to the shortcut that
  // opened the editor). It is never read by KEEP submission, handoff or proof checks.
  return { confirmation: {
    kind: 'KEEP', symbol: row.symbol, confirmedRunId: grid.state.run.id,
    cycleGeneration: row.cycle_generation, policyRevision: row.cycle_policy_revision, focusEditProtection: true,
  } };
}

// PositionControls side: a controlled one-shot request to open its existing PROTECTION editor.
// `active` is the handled request; a request id is acted on once.
export function gridProtectionRequestStart(active, request, unavailable) {
  if (!request?.id || active?.id === request.id) return { active, open: false, finish: null };
  if (unavailable) return { active: { id: request.id, done: true }, open: false, finish: { id: request.id, outcome: 'UNAVAILABLE' } };
  return { active: { id: request.id, onFinish: request.onFinish, opened: false, applied: false, done: false }, open: true, finish: null };
}

export function gridProtectionRequestMode(active, mode) {
  if (!active || active.done) return { active, finish: null };
  if (mode === 'PROTECTION') return { active: active.opened ? active : { ...active, opened: true }, finish: null };
  if (!active.opened) return { active, finish: null };
  return { active: { ...active, done: true }, finish: { id: active.id, outcome: mode ? 'SUPERSEDED' : active.applied ? 'APPLIED' : 'CLOSED' } };
}

export function gridProtectionRequestApplied(active) {
  return active && !active.done && active.opened ? { ...active, applied: true } : active;
}

export function gridProtectionRequestUnmount(active) {
  return active && !active.done ? { id: active.id, outcome: 'UNMOUNTED' } : null;
}
