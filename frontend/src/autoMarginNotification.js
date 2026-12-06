const ATTENTION = new Set(['NO_FUNDS', 'BLOCKED', 'UNCERTAIN']);

// Display policy only. Worker thresholds and margin actions are unchanged.
export function autoMarginNotification(state, { enabled, symbol, exchange } = {}) {
  if (!enabled || !state?.message || !ATTENTION.has(state.status)) return null;
  return { severity: 'warning', text: `${[symbol, exchange].filter(Boolean).join(' · ')}: ${state.message}` };
}

export function autoMarginSettingsMessage(state) {
  return state?.status === 'IDLE'
    ? 'Auto margin is enabled. No margin top-up is needed now.'
    : state?.message || '';
}
