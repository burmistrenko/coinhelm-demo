import { captureGridContext } from './gridCycleContext.js';

export function captureStopContext(data) {
  return captureGridContext(data, (data?.state?.symbols || []).filter(row => !['STOPPED', 'STOPPED_BY_SL'].includes(row.status)));
}

// Availability of an open ordinary LONG confirmation. Live keeps its existing path.
export function gridStopConfirmationReason({ tradingMode, confirmedRunId, confirmedTargets, data, blocked }) {
  if (tradingMode !== 'DEMO') return '';
  const run = data?.state?.run;
  if (data?.running !== true || !run?.id || !['STARTING', 'RUNNING', 'STOPPING'].includes(run.status)) {
    return 'There is no active Grid session.';
  }
  if (!confirmedRunId || confirmedRunId !== run.id) {
    return 'The Grid session has changed. Refresh the confirmation.';
  }
  if (blocked || run.status === 'STOPPING' || run.stop_requested) {
    return 'Management is temporarily unavailable: wait for the current grid operation to complete.';
  }
  if (!(data.state.symbols || []).some(row => !['STOPPED', 'STOPPED_BY_SL'].includes(row.status))) {
    return 'There is no active Grid session.';
  }
  try {
    if (!confirmedTargets?.length || JSON.stringify(captureStopContext(data).targets) !== JSON.stringify(confirmedTargets)) {
      return 'The cycle or cycle policy has changed. Refresh the confirmation.';
    }
  } catch (error) { return error.message; }
  return '';
}
