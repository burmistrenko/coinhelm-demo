// Availability for the original opened Demo KEEP intent; no financial mutation.
export function gridKeepConfirmationReason({ tradingMode, confirmation, data, blocked }) {
  if (tradingMode !== 'DEMO' || confirmation?.kind !== 'KEEP') return '';
  const run = data?.state?.run;
  if (!data?.running || !run?.id || run.id !== confirmation.confirmedRunId) {
    return 'The Grid session has changed. Refresh the confirmation.';
  }
  if (blocked || run.status === 'STOPPING' || run.stop_requested) {
    return 'Management is temporarily unavailable: wait for the current grid operation to complete.';
  }
  const row = data.state.symbols?.find(item => item.symbol === confirmation.symbol);
  if (!row || ['STOPPED', 'STOPPED_BY_SL', 'ERROR'].includes(row.status)) {
    return 'Grid no longer manages this coin. Refresh the confirmation.';
  }
  if (row.status === 'POSITION_ONLY') {
    return 'The position is already retained without Grid cells. This action cannot be repeated.';
  }
  if (!row.cycle_generation || row.cycle_generation !== confirmation.cycleGeneration) {
    return 'The cycle changed. Refresh the confirmation.';
  }
  if (!Number.isSafeInteger(confirmation.policyRevision) || confirmation.policyRevision < 0 || row.cycle_policy_revision !== confirmation.policyRevision) {
    return 'The cycle policy has changed. Renew the confirmation.';
  }
  return '';
}
