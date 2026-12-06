const finished = new Set(['FILLED', 'CANCELLED', 'REJECTED', 'BUY_TRAIL_CANCELLED', 'POST_ONLY_REPLACED', 'BUY_PAUSE_CANCELLED', 'REENTRY_RETIRED', 'RESEED_ABORTED']);

// shared by Extra BUY and Lifebuoy: only a quote carrying the server's verified Demo
// cash evidence shows native free USDT, reservations of other strategies and the amount available to
// this operation. Every other quote (Live, unbound, older saved quotes) keeps exactly its previous row.
export function extraBuyCashRows(quote, legacyLabel) {
  const cash = quote?.cashEvidence;
  if (!cash || cash.nativeAvailableUsdt == null || cash.reservedUsdt == null || quote.availableUsdt == null) {
    return [[legacyLabel, quote?.availableUsdt]];
  }
  return [
    ['Free on the exchange, USDT', cash.nativeAvailableUsdt],
    ['Reserved for other grids and the Calculator, USDT', cash.reservedUsdt],
    ['Available after reserves', quote.availableUsdt],
  ];
}

export function extraBuyBlockedReason({ row, exchange, disabled, nativeOrders, snapshotReady }) {
  if (!['BINANCE', 'BYBIT'].includes(exchange)) return 'Exchange not supported';
  if (disabled) return 'Wait until the current operation completes and the data is updated';
  if (row.status !== 'RUNNING' || row.buy_paused) return 'Requires a running grid with BUY orders unpaused';
  if (!snapshotReady || !Array.isArray(nativeOrders) || !Array.isArray(row.orders)) return 'We are waiting for a confirmed list of orders';
  if (nativeOrders.some((o) => o.symbol === row.symbol && String(o.side).toUpperCase() === 'BUY') ||
      row.orders.some((o) => o.side === 'Buy' && Number(o.cycle_number) === Number(row.cycle_number) && !finished.has(o.status))) {
    return 'Extra BUY is available after all BUY orders are completed';
  }
  return '';
}
