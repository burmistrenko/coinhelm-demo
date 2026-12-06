import { decimalValuesTotal, filterClosedTrades } from '../reports/closedTradeFilters.js';

// Same 60-second observation freshness as the existing margin monitor UI.
// This is a visibility warning, not an exchange or financial threshold.
export function lifebuoyMonitoringStatus(pair, now = Date.now()) {
  if (!pair || pair.status !== 'PENDING') return null;
  const o = pair.observation || {};
  const checked = Number(o.monitorCheckedAtMs);
  if (!Number.isFinite(checked) || checked <= 0 || now - checked > 60000 || checked > now)
    return { severity: 'warning', label: 'No recent bot reconciliation', message: 'There is no recent confirmation of pair verification by a working bot. The saved order status does not confirm the current observation.' };
  if (o.monitorStatus === 'BLOCKED')
    return { severity: 'warning', label: 'Reconciliation blocked', message: o.monitorMessage || 'The bot was unable to confirm the status of the pair on the exchange. Re-sending is prohibited until reconciliation.' };
  if (o.monitorStatus === 'CHECKING')
    return { severity: 'info', label: 'Reconciliation in progress', message: 'The bot checks the pair on the exchange. Last completed check: ' + new Date(checked).toLocaleString('en-US') + '.' };
  if (o.monitorStatus !== 'ACTIVE')
    return { severity: 'warning', label: 'Reconciliation needed', message: "The pair's monitoring status is unconfirmed." };
  return { severity: 'success', label: 'Pair running', message: 'The pair was verified by a working bot: ' + new Date(checked).toLocaleString('en-US') + '.' };
}

export const pairStatusLabel = (status, pair) => pair?.pairType === 'GRID_RESIDUAL' && status === 'COMPLETE' ? 'Remaining quantity closed' : ['GRID_CELL','GRID_RESIDUAL'].includes(pair?.pairType) && status === 'PENDING'
  ? 'Pair running' : pair?.cancelRequested && pair?.workflowStatus === 'STOPPED'
  ? 'Canceled' : status === 'PENDING' && pair ? lifebuoyMonitoringStatus(pair).label : ({
  GROUP_MEMBER: 'At final closure', COMPLETE: 'The pair is complete', PENDING: 'Pair running', UNKNOWN: 'Reconciliation needed',
  NO_FILL: 'No execution', EXTERNAL_CLOSE_UNCONFIRMED: 'External closure · reconciliation required',
}[status] || 'Unconfirmed');

export function scopedPairs(items, accountIds, filters = {}, now = Date.now()) {
  if (filters.period === 'CUSTOM' && filters.dateFrom && filters.dateTo && filters.dateFrom > filters.dateTo) return [];
  const selected = new Set(accountIds.map(String));
  const unique = new Map();
  for (const row of items || []) {
    if (!selected.has(String(row.accountId)) || !row.pairId) continue;
    if (filters.runId && String(row.runId) !== String(filters.runId)) continue;
    if (filters.cycleNumber != null && Number(row.cycleNumber) !== Number(filters.cycleNumber)) continue;
    if (filters.cycleGeneration && String(row.cycleGeneration) !== String(filters.cycleGeneration)) continue;
    unique.set(`${row.accountId}:${row.pairId}`, row);
  }
  const rows = [...unique.values()];
  const inPeriod = new Set(filterClosedTrades(rows, filters, now));
  const pending = new Set(filters.includePendingOutsidePeriod
    ? filterClosedTrades(rows.filter((row) => row.status === 'PENDING'), { ...filters, period: 'ALL' }, now) : []);
  return rows.filter((row) => inPeriod.has(row) || pending.has(row))
    .sort((a, b) => Number(b.closedAt) - Number(a.closedAt));
}

export function pairTotals(rows) {
  const valid = (r) => r.status === 'COMPLETE' && /^[+-]?\d+(?:\.\d+)?$/.test(String(r.pairNetBeforeFundingUsdt ?? ''));
  const complete = rows.filter(valid);
  return {
    completed: complete.length, pending: rows.filter((r) => r.status === 'PENDING').length,
    unknown: rows.filter((r) => !['PENDING', 'NO_FILL'].includes(r.status) && !valid(r)).length,
    net: complete.length ? decimalValuesTotal(complete.map((r) => r.pairNetBeforeFundingUsdt)) : null,
  };
}

export function tradePair(rows, accountId, trade) {
  const matches = rows.filter((p) => String(p.accountId) === String(accountId)
    && p.symbol === trade.symbol && p.sellOrderId && String(p.sellOrderId) === String(trade.orderId));
  return matches.length === 1 ? matches[0] : null;
}

// Shared normalized Binance/Bybit orders: only persisted native IDs establish ownership.
export function openOrderPair(rows, accountId, order) {
  const key = { Buy: 'buyOrderId', Sell: 'sellOrderId' }[order.side];
  if (!key || !order.orderId) return null;
  const matches = rows.filter((pair) => String(pair.accountId) === String(accountId)
    && pair.symbol === order.symbol && pair[key]
    && String(pair[key]) === String(order.orderId));
  return matches.length === 1 ? matches[0] : null;
}

// Stable across filtering, sorting and both tables; full identity stays in details.
export const pairReference = (pair) => pair?.pairId ? `#${String(pair.pairId).slice(0, 8)}` : '—';

// A recovery pair has its own fills. Aggregate exits have the native LONG
// average, labelled explicitly; never present a planned BUY as an execution.
export function sellPurchaseBasis(order, pair, positions = []) {
  if (order.side !== 'Sell') return null;
  const valid = (value) => value != null && String(value).trim() !== ''
    && Number.isFinite(Number(value)) && Number(value) > 0;
  if (pair) return valid(pair.buyPrice) ? { price: pair.buyPrice, label: 'Pair BUY' } : null;
  if (order.reduceOnly !== true) return null;
  const matches = positions.filter((p) => p.symbol === order.symbol
    && p.side === 'Buy' && Number(p.size) > 0);
  return matches.length === 1 && valid(matches[0].avgPrice)
    ? { price: matches[0].avgPrice, label: 'Average entry price' } : null;
}

export function sortPairHistory(rows, { completedFirst = false } = {}) {
  return [...rows].sort((a, b) => (completedFirst ? -1 : 1) * (Number(a.status === 'COMPLETE') - Number(b.status === 'COMPLETE'))
    || Number(b.closedAt) - Number(a.closedAt));
}

export function pairLegValues(pair, side, planned = false) {
  const buy = side === 'Buy';
  const valid = (v) => v != null && String(v).trim() !== '' && Number.isFinite(Number(v)) && Number(v) > 0;
  if (planned) return {
    quantity: !buy && (pair.sellOrderId || pair.sellLimitPrice != null) && valid(pair.acquiredQuantity) ? pair.acquiredQuantity : pair.requestedQuantity,
    price: buy ? pair.requestedBuyPrice ?? pair.buyLimitPrice : pair.requestedSellPrice ?? pair.sellLimitPrice,
  };
  const quantity = buy ? pair.acquiredQuantity : pair.soldQuantity;
  const price = buy ? pair.buyPrice : pair.sellPrice;
  if (valid(quantity)) return { quantity, price };
  if (quantity == null && valid(price)) return { text: 'Unconfirmed' };
  if (pair.status === 'PENDING') return { text: 'Waiting' };
  if (pair.cancelRequested && pair.workflowStatus === 'STOPPED') return { text: 'Canceled' };
  if (pair.status === 'NO_FILL') return { text: 'No execution' };
  return { text: 'Unconfirmed' };
}

// Unfinished/zero-fill pairs have no closing result yet; unknown accounting is distinct.
export const pairResultMissing = (pair) => ['PENDING', 'NO_FILL'].includes(pair?.status) ? '—' : 'Unconfirmed';
