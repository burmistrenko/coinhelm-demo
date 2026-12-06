export function buyPauseLabel(row) {
  if (row.buy_pause_state === 'PAUSING') return 'Canceling BUY orders…';
  return row.buy_paused ? 'Resume BUY' : 'Pause BUY';
}

export function buyPauseConfirmation(symbol, buyPaused, row = {}) {
  return {
    type: 'BUY_POLICY', symbol, buyPaused,
    cycleGeneration: row.cycle_generation, policyRevision: row.buy_policy_revision,
    title: buyPaused ? `Pause BUY · ${symbol}` : `Continue BUY · ${symbol}`,
    description: buyPaused
      ? 'Canceling only this grid’s BUY orders. SELL and TP/SL remain monitored; the open position is not closed.'
      : 'Restore unfilled BUY orders at their previous prices. Prices already crossed by the market wait for PostOnly placement; no market buy or center shift is performed.',
    details: [buyPaused
      ? 'If the position is completely closed during the pause, the cycle will end without a new Market entry.'
      : 'If the position is already closed, continuing will not create a new entry.'],
    confirmLabel: buyPaused ? 'Pause BUY' : 'Resume BUY',
    confirmColor: buyPaused ? 'warning' : 'success',
  };
}
