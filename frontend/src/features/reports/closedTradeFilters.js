const DAY_MS = 24 * 60 * 60 * 1000;

function timestamp(value) {
  const parsed = Number(value);
  if (Number.isFinite(parsed) && parsed > 0) {
    return parsed < 1_000_000_000_000 ? parsed * 1000 : parsed;
  }
  const parsedDate = Date.parse(String(value || ''));
  return Number.isFinite(parsedDate) ? parsedDate : null;
}

function localDateStart(value) {
  const parts = String(value || '').split('-').map(Number);
  if (parts.length !== 3 || parts.some((part) => !Number.isInteger(part))) return null;
  const [year, month, day] = parts;
  const result = new Date(year, month - 1, day).getTime();
  return Number.isFinite(result) ? result : null;
}

export function closedTradePeriodBounds(filters = {}, nowMs = Date.now()) {
  const period = String(filters.period || 'ALL');
  let fromMs = null;
  let toExclusiveMs = null;

  if (period === 'TODAY') {
    const now = new Date(nowMs);
    fromMs = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  } else if (period === '24H') {
    fromMs = nowMs - DAY_MS;
  } else if (period === '7D') {
    fromMs = nowMs - 7 * DAY_MS;
  } else if (period === '30D') {
    fromMs = nowMs - 30 * DAY_MS;
  } else if (period === 'CUSTOM') {
    fromMs = localDateStart(filters.dateFrom);
    const toStart = localDateStart(filters.dateTo);
    toExclusiveMs = toStart == null ? null : new Date(new Date(toStart).getFullYear(), new Date(toStart).getMonth(), new Date(toStart).getDate() + 1).getTime();
  }

  return { fromMs, toExclusiveMs };
}

function filterByPeriodAndSymbol(rows, filters, nowMs, timestampField) {
  const period = String(filters.period || 'ALL');
  const symbols = Array.isArray(filters.symbols)
    ? filters.symbols
    : filters.symbol && filters.symbol !== 'ALL' ? [filters.symbol] : [];
  const selectedSymbols = new Set(symbols.map((symbol) => String(symbol).trim().toUpperCase()).filter(Boolean));
  const { fromMs, toExclusiveMs } = closedTradePeriodBounds(filters, nowMs);

  return (Array.isArray(rows) ? rows : []).filter((row) => {
    if (selectedSymbols.size && !selectedSymbols.has(String(row?.symbol || '').toUpperCase())) return false;
    if (period === 'ALL') return true;
    const closedAt = timestamp(row?.[timestampField]);
    if (closedAt == null) return false;
    if (fromMs != null && closedAt < fromMs) return false;
    if (toExclusiveMs != null && closedAt >= toExclusiveMs) return false;
    return true;
  });
}

export function filterClosedTrades(rows = [], filters = {}, nowMs = Date.now()) {
  return filterByPeriodAndSymbol(rows, filters, nowMs, 'closedAt');
}

export function filterCompletedGrids(rows = [], filters = {}, nowMs = Date.now()) {
  return filterByPeriodAndSymbol(rows, filters, nowMs, 'stopped_at');
}

export function decimalValuesTotal(rawValues) {
  const values = rawValues.map((value) => {
    const match = String(value ?? '').trim().match(/^([+-]?)(\d+)(?:\.(\d+))?$/);
    return match ? { negative: match[1] === '-', whole: match[2], fraction: match[3] || '' } : null;
  }).filter(Boolean);
  const scale = values.reduce((largest, item) => Math.max(largest, item.fraction.length), 0);
  const total = values.reduce((sum, item) => {
    const units = BigInt(`${item.whole}${item.fraction.padEnd(scale, '0')}`);
    return sum + (item.negative ? -units : units);
  }, 0n);
  if (scale === 0) return total.toString();
  const sign = total < 0n ? '-' : '';
  const digits = (total < 0n ? -total : total).toString().padStart(scale + 1, '0');
  const whole = digits.slice(0, -scale);
  const fraction = digits.slice(-scale).replace(/0+$/, '');
  return fraction ? `${sign}${whole}.${fraction}` : `${sign}${whole}`;
}

export function closedTradesPnlTotal(rows = []) {
  const items = Array.isArray(rows) ? rows : [];
  if (items.some((row) => row?.closedPnl == null || String(row.closedPnl).trim() === '')) return null;
  return decimalValuesTotal(items.map((row) => row?.closedPnl));
}

export function closedTradesGrossPnlTotal(rows = []) {
  const items = Array.isArray(rows) ? rows : [];
  if (items.some((row) => row?.grossPnlUsdt == null || String(row.grossPnlUsdt).trim() === "")) return null;
  return decimalValuesTotal(items.map((row) => row.grossPnlUsdt));
}

export function closedTradesMarketNetTotal(rows = []) {
  const items = Array.isArray(rows) ? rows : [];
  if (items.some((row) => row?.netPnlMarketUsdt == null || String(row.netPnlMarketUsdt).trim() === '')) return null;
  return decimalValuesTotal(items.map((row) => row.netPnlMarketUsdt));
}

export function closedTradesFeeTotals(rows = []) {
  if ((Array.isArray(rows) ? rows : []).some((row) => !Object.keys(row?.feeByAsset || {}).length)) return {};
  const totals = new Map();
  for (const row of Array.isArray(rows) ? rows : []) {
    for (const [asset, amount] of Object.entries(row?.feeByAsset || {})) {
      const values = totals.get(asset) || [];
      values.push(amount);
      totals.set(asset, values);
    }
  }
  return Object.fromEntries(Array.from(totals, ([asset, values]) => [asset, decimalValuesTotal(values)]));
}

export function completedGridsGrossTotal(rows = []) {
  const values = (Array.isArray(rows) ? rows : [])
    .map((row) => row?.gross_pnl_usdt)
    .filter((value) => value != null && String(value).trim() !== '');
  return values.length ? decimalValuesTotal(values) : null;
}

export function completedGridsMarketNetTotal(rows = [], field = "net_pnl_market_usdt") {
  const values = (Array.isArray(rows) ? rows : [])
    .map((row) => row?.[field])
    .filter((value) => value != null && String(value).trim() !== '');
  return values.length ? decimalValuesTotal(values) : null;
}

export function completedGridsFeeTotals(rows = []) {
  const totals = new Map();
  for (const row of Array.isArray(rows) ? rows : []) {
    for (const [asset, amount] of Object.entries(row?.fee_by_asset || {})) {
      const values = totals.get(asset) || [];
      values.push(amount);
      totals.set(asset, values);
    }
  }
  return Object.fromEntries(Array.from(totals, ([asset, values]) => [asset, decimalValuesTotal(values)]));
}
