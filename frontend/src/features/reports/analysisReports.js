import { completedGridsMarketNetTotal } from './closedTradeFilters.js';

// Preserve exact API amounts and account identity; presentation alone merges the rows.
export function mergeAccountGridHistory(accounts, historyByAccount) {
  return accounts.flatMap((account) => (historyByAccount[account.id] || []).map((row) => ({
    ...row, reportAccount: account,
  }))).sort((left, right) => {
    const time = (value) => {
      const parsed = value ? Date.parse(value) : NaN;
      return Number.isFinite(parsed) ? parsed : -Infinity;
    };
    const leftTime = time(left.stopped_at);
    const rightTime = time(right.stopped_at);
    return leftTime === rightTime ? 0 : leftTime > rightTime ? -1 : 1;
  });
}

export function reportGridNet(row, exchange = row.reportAccount?.exchange) {
  const amount = exchange === 'BINANCE' ? row.net_pnl_market_usdt : row.net_pnl_usdt;
  return /^[+-]?\d+(?:\.\d+)?$/.test(String(amount ?? '').trim()) ? amount : null;
}

export function reportGridNetSummary(rows, exchange) {
  const values = rows.map((row) => ({ net: reportGridNet(row, exchange) }));
  return {
    total: completedGridsMarketNetTotal(values, 'net'),
    missingCount: values.filter((row) => row.net == null).length,
  };
}

export function reportCloseLabel(method, fallback = '—') {
  return {
    TAKE_PROFIT: 'TP', STOP_LOSS: 'SL',
    KEEP_POSITION_TAKE_PROFIT: 'TP after Keep',
    KEEP_POSITION_STOP_LOSS: 'SL after Keep',
    KEEP_POSITION: 'Keep · reconciling', MANUAL: 'Manual',
    STOP_SYMBOL: 'Stopped',
    STOP_WHEN_FLAT: 'After the position closes',
  }[method] || method || fallback;
}

export function reportGridTime(value) {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) return { date: '—', time: '' };
  return {
    date: date.toLocaleDateString('en-US', { day: '2-digit', month: '2-digit', year: '2-digit' }),
    time: date.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
  };
}

// Only reorder displayed results; retain the original order for ties.
export function sortReportGrids(rows, sort = {}, netForRow = reportGridNet) {
  if (!['net', 'symbol'].includes(sort.field)) return rows;
  const direction = sort.direction === 'asc' ? 1 : -1;
  return [...rows].sort((left, right) => {
    if (sort.field === 'symbol') return direction * String(left.symbol || '').localeCompare(String(right.symbol || ''), 'en');
    const numericNet = (row) => {
      const value = netForRow(row);
      return value == null || String(value).trim() === '' || !Number.isFinite(Number(value)) ? null : Number(value);
    };
    const leftNet = numericNet(left);
    const rightNet = numericNet(right);
    if (leftNet == null) return rightNet == null ? 0 : 1;
    if (rightNet == null) return -1;
    return direction * (leftNet - rightNet);
  });
}

export function selectReportAccounts(accounts, selectedIds) {
  if (selectedIds === undefined) return accounts.slice(0, 1);
  return selectedIds === null ? accounts : accounts.filter((account) => selectedIds.includes(account.id));
}

export const reportMoney = (value, digits = 2) => value == null || String(value).trim() === '' || !Number.isFinite(Number(value))
  ? '—' : Number(value).toLocaleString('en-US', { minimumFractionDigits: digits === 2 ? 2 : 0, maximumFractionDigits: digits });
export const reportSignedMoney = (value) => value == null || String(value).trim() === '' || !Number.isFinite(Number(value))
  ? '—' : `${Number(value) > 0 ? '+' : Number(value) < 0 ? '−' : ''}${reportMoney(Math.abs(Number(value)))}`;
