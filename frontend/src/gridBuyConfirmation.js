// Revalidate the opened Demo BUY action without replacing its captured proof.
export function gridBuyConfirmationReason({ tradingMode, confirmation, data, blocked }) {
  if (tradingMode !== 'DEMO') return '';
  const run = data?.state?.run;
  if (data?.running !== true || !run?.id) return 'There is no active Grid session.';
  if (!confirmation?.confirmedRunId || confirmation.confirmedRunId !== run.id) {
    return 'The Grid session has changed. Refresh the confirmation.';
  }
  if (blocked || run.status === 'STOPPING' || run.stop_requested) {
    return 'Management is temporarily unavailable: wait for the current grid operation to complete.';
  }
  const row = data.state.symbols?.find(item => item.symbol === confirmation.symbol);
  if (run.status !== 'RUNNING' || row?.status !== 'RUNNING') {
    return 'BUY pause and resume are available only for a running Grid. Refresh the confirmation.';
  }
  if (!row.cycle_generation || !Number.isSafeInteger(row.buy_policy_revision) ||
      row.cycle_generation !== confirmation.cycleGeneration || row.buy_policy_revision !== confirmation.policyRevision) {
    return 'The cycle or BUY policy changed. Refresh the confirmation.';
  }
  if (row.buy_pause_state === 'PAUSING' || row.buy_pause_command_id) {
    return 'Wait for the exchange to confirm BUY cancellation.';
  }
  if (confirmation.buyPaused ? row.buy_paused !== false || row.buy_pause_state !== 'ACTIVE'
    : row.buy_paused !== true || row.buy_pause_state !== 'PAUSED') {
    return 'BUY mode changed. Refresh the confirmation.';
  }
  return '';
}
