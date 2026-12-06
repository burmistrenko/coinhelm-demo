const localized = (value, digits, minimumFractionDigits = 0) => Number(value).toLocaleString('en-US', {
  minimumFractionDigits,
  maximumFractionDigits: digits,
});

export const DASHBOARD_ACCOUNT_STORAGE_KEY = 'coinhelm.dashboard.accountId';

export function readStoredDashboardAccountId(storage) {
  try {
    return storage?.getItem(DASHBOARD_ACCOUNT_STORAGE_KEY) || '';
  } catch {
    return '';
  }
}

export function storeDashboardAccountId(storage, accountId) {
  if (!accountId) return;
  try {
    storage?.setItem(DASHBOARD_ACCOUNT_STORAGE_KEY, accountId);
  } catch {
    // Dashboard selection still works when browser storage is unavailable.
  }
}

export function selectDashboardAccountId(accounts, preferredId = '') {
  const items = Array.isArray(accounts) ? accounts : [];
  return items.some((item) => item?.id === preferredId) ? preferredId : items[0]?.id || '';
}

export function dashboardResponseMatches({
  requestId, latestRequestId, requestedAccountId, currentAccountId, snapshot,
}) {
  return requestId === latestRequestId
    && requestedAccountId === currentAccountId
    && snapshot?.exchangeAccount?.id === requestedAccountId;
}

export function dashboardRefreshAllowed({ quiet, inFlight, retryAt = 0, now = Date.now() }) {
  return !(quiet && (Number(inFlight) > 0 || now < retryAt));
}

export function positionPriceDigits(raw) {
  const value = Math.abs(Number(raw));
  if (!Number.isFinite(value)) return 0;
  if (value >= 1000) return 2;
  if (value >= 10) return 3;
  if (value >= 1) return 4;
  if (value >= 0.01) return 5;
  return 6;
}

export function formatPositionPrice(raw) {
  const value = Number(raw);
  return Number.isFinite(value) ? localized(value, positionPriceDigits(value)) : '—';
}

export function formatOptionalPositionPrice(raw) {
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? formatPositionPrice(value) : '—';
}

export function formatPositionPnl(raw) {
  const value = Number(raw);
  return Number.isFinite(value) ? localized(value, 2, 2) : '—';
}

export function positionPriceChangePct(entryRaw, markRaw) {
  const entry = Number(entryRaw);
  const mark = Number(markRaw);
  if (!Number.isFinite(entry) || entry <= 0 || !Number.isFinite(mark)) return null;
  return ((mark - entry) / entry) * 100;
}

export function formatPositionPriceChange(entryRaw, markRaw) {
  const change = positionPriceChangePct(entryRaw, markRaw);
  if (change == null) return '—';
  const display = Math.abs(change) < 0.0005 ? 0 : change;
  return `${display > 0 ? '+' : ''}${localized(display, 3)}%`;
}

export const LIQUIDATION_WARNING_DISTANCE_PCT = 3;

export function positionLiquidationDistancePct({ side, markPrice, liquidationPrice }) {
  const mark = Number(markPrice);
  const liquidation = Number(liquidationPrice);
  if (!Number.isFinite(mark) || mark <= 0 || !Number.isFinite(liquidation) || liquidation <= 0) return null;
  if (side === 'Buy') return ((mark - liquidation) / mark) * 100;
  if (side === 'Sell') return ((liquidation - mark) / mark) * 100;
  return null;
}

export function isLiquidationWarning(position) {
  const distance = positionLiquidationDistancePct(position);
  return distance != null && distance <= LIQUIDATION_WARNING_DISTANCE_PCT;
}

export function formatLiquidationDistance(distance) {
  if (distance == null) return 'Distance unknown';
  if (distance <= 0) return 'Mark Price reached the level';
  if (distance < 0.01) return 'Distance to liquidation < 0.01%';
  return `Distance to liquidation: ${localized(distance, 2, 2)}%`;
}

export function isWarningOpenOrderStatus(raw) {
  return String(raw || '').trim().toUpperCase() === 'UNTRIGGERED';
}

export function openOrderPurpose(raw) {
  return {
    FINAL_CLOSE: { label: 'Final TP', color: 'info' },
    PARTIAL_CLOSE: { label: 'Partial closure', color: 'warning' },
    NEUTRAL_CELL: { label: 'Neutral cell', color: 'info' },
    NEUTRAL_CLOSE: { label: 'Closing Neutral', color: 'info' },
    SHORT_ENTRY: { label: 'SHORT entry', color: 'info' },
    SHORT_CELL: { label: 'SHORT cell', color: 'info' },
    SHORT_CLOSE: { label: 'Closing SHORT', color: 'info' },
    CELL_BUY: { label: 'BUY cell', color: 'success' },
    CELL_SELL: { label: 'SELL cell', color: 'default' },
    GRID_PROTECTION: { label: 'Grid protection', color: 'info' },
    CALCULATOR_ENTRY: { label: 'Calculator entry', color: 'default' },
    CALCULATOR_TP: { label: 'Calculator TP', color: 'info' },
    CALCULATOR_PROTECTION: { label: 'Calculator protection', color: 'info' },
  }[String(raw || '').trim().toUpperCase()] || null;
}

export function openOrderStatusLabel(raw) {
  const status = normalizeOpenOrderStatus(raw);
  return {
    NEW: 'Awaiting fill',
    PARTIALLYFILLED: 'Partially filled',
    UNTRIGGERED: 'Waiting for a trigger',
    TRIGGERED: 'Triggered',
    PENDINGNEW: 'Submitting',
    PENDINGCANCEL: 'Canceling',
    FILLED: 'Filled',
    CANCELLED: 'Canceled',
    CANCELED: 'Canceled',
    REJECTED: 'Rejected',
    DEACTIVATED: 'Disabled',
    PARTIALLYFILLEDCANCELED: 'Partially filled, then canceled',
    PARTIALLYFILLEDCANCELLED: 'Partially filled, then canceled',
  }[status] || raw || '—';
}

export function normalizeOpenOrderStatus(raw) {
  return String(raw || '').trim().toUpperCase();
}

export function openOrderDirectionCode(row = {}) {
  const side = String(row.side || '').trim().toUpperCase();
  if (side === 'BUY') return row.reduceOnly ? 'SHORT' : 'LONG';
  if (side === 'SELL') return row.reduceOnly ? 'LONG' : 'SHORT';
  return '';
}

export function openOrderIntentCode(row = {}) {
  const side = String(row.side || '').trim().toUpperCase();
  if (side !== 'BUY' && side !== 'SELL') return '';
  return row.reduceOnly ? 'CLOSE' : 'OPEN';
}

export function filterOpenOrders(rows, { symbol = 'ALL', intent = 'ALL', status = 'ALL' } = {}) {
  const normalizedSymbol = String(symbol || 'ALL').trim().toUpperCase();
  const normalizedIntent = String(intent || 'ALL').trim().toUpperCase();
  const normalizedStatus = normalizeOpenOrderStatus(status || 'ALL');
  return (Array.isArray(rows) ? rows : []).filter((row) => (
    (normalizedSymbol === 'ALL' || String(row?.symbol || '').trim().toUpperCase() === normalizedSymbol)
    && (normalizedIntent === 'ALL' || openOrderIntentCode(row) === normalizedIntent)
    && (normalizedStatus === 'ALL' || normalizeOpenOrderStatus(row?.status) === normalizedStatus)
  ));
}

export function formatOpenOrderCreatedAt(raw) {
  if (raw == null || raw === '') return '—';
  const numeric = Number(raw);
  const value = Number.isFinite(numeric)
    ? (Math.abs(numeric) < 1e12 ? numeric * 1000 : numeric)
    : raw;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('en-US');
}

export function openOrderTargetPrice(row = {}) {
  const limitPrice = Number(row.price);
  if (Number.isFinite(limitPrice) && limitPrice > 0) return limitPrice;
  const triggerPrice = Number(row.triggerPrice);
  return Number.isFinite(triggerPrice) && triggerPrice > 0 ? triggerPrice : null;
}

export function formatOpenOrderDistance(targetRaw, currentRaw) {
  const target = Number(targetRaw);
  const current = Number(currentRaw);
  if (!Number.isFinite(target) || target <= 0 || !Number.isFinite(current) || current <= 0) return '—';
  const differencePct = ((target - current) / current) * 100;
  if (Math.abs(differencePct) < 0.0005) return 'At the level';
  return `${differencePct > 0 ? '↑' : '↓'} ${localized(Math.abs(differencePct), 3)}%`;
}

export function sortOpenOrdersByDistance(rows, direction) {
  if (!direction) return rows;
  const distance = (row) => {
    const target = Number(openOrderTargetPrice(row));
    const current = Number(row.currentPrice);
    return Number.isFinite(target) && target > 0 && Number.isFinite(current) && current > 0
      ? Math.abs((target - current) / current)
      : null;
  };
  return [...rows].sort((left, right) => {
    const a = distance(left);
    const b = distance(right);
    if (a === null) return b === null ? 0 : 1;
    if (b === null) return -1;
    return (a - b) * (direction === 'desc' ? -1 : 1);
  });
}

export function dashboardSnapshotState(data, error = '') {
  if (data) return 'READY';
  return error ? 'ERROR' : 'LOADING';
}
