import { captureCycleContext } from './gridCycleContext.js';
import { cyclePolicyRows } from './gridCyclePolicy.js';

// Keep the opened Demo confirmation tied to its original target set and proof.
export function gridCycleConfirmationReason({ tradingMode, confirmation, data, blocked }) {
  if (tradingMode !== 'DEMO') return '';
  const run = data?.state?.run;
  if (data?.running !== true || !run?.id || !['STARTING', 'RUNNING', 'STOPPING'].includes(run.status)) {
    return 'There is no active Grid session.';
  }
  const confirmed = confirmation?.confirmedContext;
  if (!confirmed || confirmed.runId !== run.id) {
    return 'The Grid session has changed. Refresh the confirmation.';
  }
  if (blocked || run.status === 'STOPPING' || run.stop_requested) {
    return 'Management is temporarily unavailable: wait for the current grid operation to complete.';
  }
  const changed = 'The cycle or cycle policy has changed. Refresh the confirmation.';
  const rows = cyclePolicyRows(data.state.symbols || []).filter(row => !confirmation.symbol || row.symbol === confirmation.symbol);
  if (!rows.length || rows.every(row => row.stop_after_cycle === confirmation.stopAfterCycle)) return changed;
  try {
    const current = captureCycleContext(data, confirmation.symbol);
    if (JSON.stringify(current.targets) !== JSON.stringify(confirmed.targets)) return changed;
  } catch (error) { return error.message; }
  return '';
}
