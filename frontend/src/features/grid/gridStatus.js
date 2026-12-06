const TRANSIENT_BYBIT_PREFIX = 'Temporary Bybit error;';
const TERMINAL_GRID_STATUSES = new Set(['STOPPED', 'STOPPED_BY_SL', 'ERROR']);

const symbolKey = (value) => String(value || '').trim().toUpperCase();

export function isTerminalGridStatus(status) {
  return TERMINAL_GRID_STATUSES.has(String(status || '').trim().toUpperCase());
}

export function visibleWorkingGridSymbols({
  rows = [],
  positions = [],
  openOrders = [],
  positionsSnapshotAvailable = false,
  ordersSnapshotAvailable = false,
}) {
  // A completed lifecycle cannot regain ownership when another trade reuses
  // its ticker, even while exchange snapshots are loading.
  const candidates = rows.filter((row) => !isTerminalGridStatus(row?.status) || String(row?.status).toUpperCase() === 'ERROR');
  if (!positionsSnapshotAvailable || !ordersSnapshotAvailable) return candidates;

  return candidates.filter((row) => {
    // Keep failed starts readable even when no exposure was created.
    if (String(row?.status).toUpperCase() === 'ERROR') return true;
    const positionOnly = row?.status === 'POSITION_ONLY';
    if (positionOnly && (row.error_text || row.close_method === 'GRID_ACTIVATION_BLOCKED')) return true;
    if (!positionOnly && !isTerminalGridStatus(row?.status)) return true;

    const symbol = symbolKey(row?.symbol);
    const position = gridPositionForSymbol(row, positions);
    if (position) {
      // Missing facts are not proof that a retained position is flat.
      const numericSize = typeof position.size === 'number'
        || (typeof position.size === 'string' && position.size.trim() !== '');
      const size = Number(position.size);
      if (!numericSize || !Number.isFinite(size) || Math.abs(size) > 0) return true;
    }

    return openOrders.some((order) => symbolKey(order?.symbol) === symbol && !['CALCULATOR', 'EXTERNAL'].includes(order.initiator));
  });
}

export function gridPositionForSymbol(row, positions = []) {
  if (isTerminalGridStatus(row?.status)) return undefined;
  return positions.find((item) => symbolKey(item?.symbol) === symbolKey(row?.symbol)
    && !['CALCULATOR', 'EXTERNAL'].includes(item.initiator));
}

export function gridErrorSeverity(errorText) {
  return String(errorText || '').startsWith(TRANSIENT_BYBIT_PREFIX) ? 'warning' : 'error';
}

export function gridAdditionResult(pending, snapshot) {
  // A render or an already in-flight poll may still contain the previous launch.
  if (!pending || !snapshot || !(snapshot.gridSnapshotRequestId >= pending.minimumSnapshotRequestId)) return { done: false };
  if (!snapshot.running || (snapshot.state?.run?.id && snapshot.state.run.id !== pending.runId)) {
    return { done: true, sessionChanged: true };
  }
  const rows = pending.symbols.map(symbol => snapshot.state?.symbols?.find(row => row.symbol === symbol));
  if (rows.some(row => !row || row.status === 'STARTING' || (row.status === 'ENTERING' && row.entry_price == null))) return { done: false };
  return { done: true, failures: rows.filter(row => row.status !== 'RUNNING' && !(row.status === 'ENTERING' && row.entry_price != null)) };
}


export function gridSymbolCommandResult(pending, command, snapshot) {
  if (command?.status === 'ERROR') return { done: true, error: command.error || 'The command failed.' };
  if (command?.status !== 'DONE' || !snapshot) return { done: false };
  const row = snapshot.state?.symbols?.find((item) => item.symbol === pending.symbol);
  if (row?.status === 'ERROR') return { done: true, error: row.error_text || 'The command failed.' };
  if (pending.kind === 'KEEP') return { done: row?.status === 'POSITION_ONLY' || (['STOPPED', 'STOPPED_BY_SL'].includes(row?.status) && String(row?.close_method || '').startsWith('KEEP_POSITION')) };
  if (pending.kind === 'STOP') return { done: snapshot.running === false || ['STOPPED', 'STOPPED_BY_SL'].includes(row?.status) };
  return { done: row?.status === 'RUNNING' && Number(row.cycle_number) > Number(pending.cycleNumber) };
}

// Demo RESTART recovered by its original request UUID. A legitimate restart
// replaces the cycle on the SAME run/coin: the worker increments cycle_number exactly once and the
// cycle trigger issues a new cycle_generation. So the only cycle this command alone proves is
// original + 1 with a valid generation different from the original. The generic KEEP/STOP
// generation fence cannot apply to RESTART. DONE alone, RESTARTING (incl. failed fresh
// calculation), STARTING and ENTERING are pending stages, never success.
// Missing/malformed cycle facts, or command-status facts that disagree with the fresh snapshot
// (concurrent reads), are UNKNOWN: keep waiting, never success, never clear, never resend.
// A verified different cycle (+2 or more, foreign generation, lower cycle, other run/coin) ends with
// the shared neutral sentence: it neither confirms this command nor blames another action.
export const GRID_RESTART_CONTEXT_CHANGED = 'The original command has finished; the current Grid or cycle has changed. Check its state separately.';
const RESTART_UNCONFIRMED = 'The restart response is not confirmed. Checking the original command; no repeat command is being sent.';
const GENERATION_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const cycleGenerationFact = (value) => (typeof value === 'string' && GENERATION_PATTERN.test(value) ? value.toLowerCase() : null);
const cycleNumberFact = (value) => {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value >= 0 ? value : null;
  if (typeof value === 'string' && /^\d{1,15}$/.test(value)) return Number(value);
  return null;
};
export function gridRestartRecoveryResult(pending, command, snapshot) {
  const symbol = pending.symbol;
  if (command?.status === 'ERROR') return { done: true, error: command.error || 'The command failed.' };
  if (command?.status !== 'DONE') {
    return { done: false, notice: { severity: 'info', text: `${symbol}: the original restart command was accepted and is waiting to be executed. No repeat command is being sent.` } };
  }
  if (!snapshot) return { done: false };
  if (!snapshot.state?.run || snapshot.state.run.id !== pending.runId) return { done: true, error: GRID_RESTART_CONTEXT_CHANGED };
  const row = snapshot.state?.symbols?.find((item) => item.symbol === symbol);
  if (!row) return { done: true, error: GRID_RESTART_CONTEXT_CHANGED };
  const unknown = { done: false, notice: { severity: 'warning', text: RESTART_UNCONFIRMED } };
  const original = cycleNumberFact(pending.cycleNumber);
  const originalGeneration = cycleGenerationFact(pending.cycleGeneration);
  const current = cycleNumberFact(row.cycle_number);
  const generation = cycleGenerationFact(row.cycle_generation);
  if (original === null || originalGeneration === null || current === null || generation === null) return unknown;
  // The original-UUID status reports the current cycle of the same run/coin; it must agree with the
  // fresh snapshot before any conclusion. A disagreement is a concurrent read, retried next poll.
  if (cycleNumberFact(command.cycleNumber) !== current || cycleGenerationFact(command.cycleGeneration) !== generation) return unknown;
  const originalCycle = current === original && generation === originalGeneration;
  const successor = current === original + 1 && generation !== originalGeneration;
  if (!originalCycle && !successor) return { done: true, error: GRID_RESTART_CONTEXT_CHANGED };
  // A row ERROR belongs to this request only once the cycle is confirmed as the original or its
  // exact +1 successor; a foreign/unknown cycle's error_text is never borrowed.
  if (row.status === 'ERROR') return { done: true, error: row.error_text || 'The command failed.' };
  if (['STOPPED', 'STOPPED_BY_SL'].includes(row.status) || snapshot.running === false) {
    return { done: true, error: `${symbol}: the original restart command has finished, but the new Grid is not running — the coin is stopped. No repeat command was sent.` };
  }
  if (row.status === 'RESTARTING' && row.error_text) {
    return { done: false, notice: { severity: 'warning', text: `${symbol}: ${row.error_text} The new Grid has not started yet; no repeat command is being sent.` } };
  }
  if (originalCycle) {
    return { done: false, notice: { severity: 'info', text: `${symbol}: closing the current cycle and preparing a new calculation…` } };
  }
  if (row.status === 'RUNNING') return { done: true };
  if (['STARTING', 'ENTERING', 'RESTARTING'].includes(row.status)) {
    return { done: false, notice: { severity: 'info', text: `${symbol}: the new cycle has been calculated; waiting for a confirmed entry…` } };
  }
  // The successor is in a different lifecycle (e.g. retained position or closing): the new Grid
  // is not confirmed running. Report the neutral changed-context result; no cause is asserted.
  return { done: true, error: GRID_RESTART_CONTEXT_CHANGED };
}

export function gridCloseMethodLabel(method, fallback = '—') {
  return {
    KEEP_POSITION_TAKE_PROFIT: 'Take Profit after “Keep position”',
    KEEP_POSITION_STOP_LOSS: 'Stop Loss after “Keep position”',
    KEEP_POSITION: 'After “Keep position” · reason being reconciled',
    TAKE_PROFIT: 'Take Profit', STOP_LOSS: 'Stop Loss',
    GRID_CELLS: 'Closed by Grid cell orders',
    STOP_WHEN_FLAT: 'Stopping after closing a position',
    GRID_DOWNSIDE_PROTECTION: 'Protection below the BUY grid',
    GRID_UPSIDE_PROTECTION: 'Protection above the SELL grid',
    MANUAL: 'Closed manually', STOP_SYMBOL: 'Stop and close',
    STOP_ALL: 'Whole Grid session stopped', CLOSE_POSITION: 'Position closed by command',
    LIQUIDATION: 'Liquidation', LIQUIDATED: 'Liquidation',
    EMERGENCY_BROKEN_GRID: 'Emergency close · grid broken',
  }[method] || method || fallback;
}
