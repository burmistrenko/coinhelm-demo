import { gridFirstEntryPrice } from './gridPositionControl.js';

// Trading NET and complete cycle cash are different measures. Never infer
// zero funding, or substitute the former when the latter is unconfirmed.
export function completedCycleFunding(row = {}) {
  if (!Object.hasOwn(row, 'funding_usdt') && !Object.hasOwn(row, 'full_cycle_net_usdt')) return null;
  const amount = value => value != null && String(value).trim() !== '' && Number.isFinite(Number(value)) ? value : null;
  return { funding: amount(row.funding_usdt), total: amount(row.full_cycle_net_usdt),
    estimated: Number(row.fee_by_asset?.BNB) > 0,
    bnbMark: amount(row.fee_marks?.BNB?.price) };
}

export function completedGridResultStatus(row, isBinance) {
  const net = isBinance ? row.net_pnl_market_usdt : row.net_pnl_usdt;
  if (net != null && net !== '' && Number.isFinite(Number(net))) return '';
  if (row.history_warning) return row.history_warning;
  const status = isBinance ? row.market_pnl_status : row.pnl_breakdown_status;
  if (status === 'LOADING' || status === 'REFRESHING') return 'Reconciling exchange history…';
  if (status === 'NOT_APPLICABLE') return 'No confirmed closing orders';
  if (status === 'INCOMPLETE') return 'Not all closures are confirmed by exchange history';
  if (row.gross_pnl_usdt != null) return 'NET is awaiting confirmation of fees and their valuation in USDT';
  return 'The exchange result has not yet been confirmed';
}

export function cycleEntryPriceChange(report = {}) {
  const orders = report.orders || [];
  // Same fixed activated-cycle basis as the working Grid card, never the
  // changing position average or the plan from a different cycle.
  const center = Number(report.plan?.center_price);
  const type = report.cycle?.grid_type;
  const basis = type === 'SHORT' ? Number(report.plan?.first_entry_price) : center;
  const entryPrice = type === 'NEUTRAL' || type === 'SHORT'
    ? (Number.isFinite(basis) && basis > 0 ? basis : null)
    : gridFirstEntryPrice({ ...(report.plan || {}), orders });
  const finalOrder = orders.find(order => order.role === 'FINAL_CLOSE'
    && order.exchange_order_id === report.cycle?.final_close_order_id
    && order.status?.startsWith('FILLED'));
  // An external native liquidation is proof on the archived cycle, never a fabricated owned order.
  const nativeLiquidation = ['NEUTRAL', 'SHORT'].includes(type)
    && report.cycle?.close_method === 'LIQUIDATION' && report.cycle?.final_close_order_id;
  const raw = finalOrder?.price ?? (nativeLiquidation ? report.cycle.final_close_price : null);
  const closePrice = raw != null && String(raw).trim() !== '' && Number.isFinite(Number(raw)) && Number(raw) > 0
    ? Number(raw) : null;
  const change = entryPrice != null && closePrice != null ? closePrice - entryPrice : null;
  return { entryPrice, closePrice, change, changePct: change == null ? null : change / entryPrice * 100 };
}

export function formatCycleDuration(startedAt, stoppedAt) {
  if (!startedAt || !stoppedAt) return '—';
  const elapsedMs = new Date(stoppedAt).getTime() - new Date(startedAt).getTime();
  if (!Number.isFinite(elapsedMs) || elapsedMs < 0) return '—';
  const totalMinutes = Math.floor(elapsedMs / 60000);
  if (totalMinutes < 1) return '< 1 min';
  const days = Math.floor(totalMinutes / 1440);
  const hours = Math.floor((totalMinutes % 1440) / 60);
  const minutes = totalMinutes % 60;
  return [
    days ? `${days} d` : '',
    hours ? `${hours} h` : '',
    minutes ? `${minutes} min` : '',
  ].filter(Boolean).join(' ');
}

export function cycleFeeTotalsText(fees, formatNumber) {
  const rows = Object.entries(fees || {});
  return rows.length
    ? rows.map(([asset, amount]) => `${formatNumber(amount)} ${asset}`).join(' + ')
    : '0';
}

export function signedCycleMoney(value) {
  if (value == null || value === '' || !Number.isFinite(Number(value))) return '—';
  const amount = Number(value);
  const formatted = amount.toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${amount > 0 ? '+' : ''}${formatted} USDT`;
}

export function cycleReportRefreshing(cycle = {}) {
  return ['LOADING', 'REFRESHING'].includes(cycle.market_pnl_status)
    || ['LOADING', 'REFRESHING'].includes(cycle.pnl_breakdown_status);
}
