export const marketPeriods = [
  { value: '5m', label: '5m', interval: '1', limit: 20, visible: 6 },
  { value: '15m', label: '15m', interval: '1', limit: 20, visible: 16 },
  { value: '1h', label: '1h', interval: '1', limit: 61 },
  { value: '4h', label: '4h', interval: '3', limit: 81 },
  { value: '24h', label: '24h', interval: '15', limit: 97 },
  { value: '7d', label: '7d', interval: '60', limit: 169 },
  { value: '30d', label: '30d', interval: '60', limit: 721 },
  { value: '90d', label: '90d', interval: '240', limit: 541 },
  { value: '180d', label: '6mo', interval: 'D', limit: 181 },
];

export const marketOptions = [
  'BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'BNBUSDT', 'DOGEUSDT',
  'ADAUSDT', 'AVAXUSDT', 'LINKUSDT', 'DOTUSDT', 'LTCUSDT', 'BCHUSDT',
  'SUIUSDT', 'TONUSDT', 'TRXUSDT', 'NEARUSDT', 'APTUSDT', 'ARBUSDT',
  'OPUSDT', 'UNIUSDT',
];

export const marketColors = [
  '#2563eb', '#2dd4bf', '#f97316', '#22d3ee', '#a78bfa', '#34d399',
  '#facc15', '#c084fc', '#f472b6', '#60a5fa', '#818cf8', '#e879f9',
];

const marketOptionRank = new Map(marketOptions.map((symbol, index) => [symbol, index]));

export function normalizeSymbol(value) {
  const clean = String(value || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
  if (!clean) return '';
  return clean.endsWith('USDT') ? clean : `${clean}USDT`;
}

export function sortMarketSymbols(values) {
  return Array.from(new Set((values || []).map(normalizeSymbol).filter(Boolean))).sort((left, right) => {
    const leftRank = marketOptionRank.get(left);
    const rightRank = marketOptionRank.get(right);
    if (leftRank != null && rightRank != null) return leftRank - rightRank;
    if (leftRank != null) return -1;
    if (rightRank != null) return 1;
    return left.localeCompare(right);
  });
}

export function marketColorForSymbol(value) {
  const symbol = normalizeSymbol(value);
  const ranked = marketOptionRank.get(symbol);
  if (ranked != null) return marketColors[ranked % marketColors.length];
  let hash = 0;
  for (const character of symbol) hash = ((hash * 31) + character.charCodeAt(0)) >>> 0;
  return marketColors[hash % marketColors.length];
}

export function marketColorsForSymbols(values) {
  const symbols = sortMarketSymbols(values);
  const colors = new Map();
  const used = new Set();
  // Reserve the usual colors first, then give collisions unused colors.
  for (const symbol of symbols) {
    const color = marketColorForSymbol(symbol);
    if (!used.has(color)) {
      colors.set(symbol, color);
      used.add(color);
    }
  }
  for (const symbol of symbols) {
    if (colors.has(symbol)) continue;
    let color = marketColors.find(candidate => !used.has(candidate));
    if (!color) {
      let hue = 0;
      do { color = `hsl(${hue++}, 75%, 65%)`; } while (used.has(color));
    }
    colors.set(symbol, color);
    used.add(color);
  }
  return colors;
}

export function coinName(symbol) {
  return String(symbol || '').replace(/USDT$/, '');
}

export function compareCandles(candles) {
  const rows = (candles || []).map((row) => ({
    time: Math.floor(Number(row.startedAt) / 1000),
    price: Number(row.close),
  })).filter((row) => Number.isFinite(row.time) && Number.isFinite(row.price) && row.price > 0);
  if (!rows.length) return null;
  const first = rows[0].price;
  let peak = first;
  let trough = first;
  let maxDrawdownPct = 0;
  let maxRisePct = 0;
  rows.slice(1).forEach((row) => {
    peak = Math.max(peak, row.price);
    trough = Math.min(trough, row.price);
    maxDrawdownPct = Math.min(maxDrawdownPct, (row.price / peak - 1) * 100);
    maxRisePct = Math.max(maxRisePct, (row.price / trough - 1) * 100);
  });
  return {
    points: rows.map((row) => ({ ...row, value: (row.price / first - 1) * 100 })),
    firstPrice: first,
    lastPrice: rows.at(-1).price,
    changePct: (rows.at(-1).price / first - 1) * 100,
    maxDrawdownPct,
    maxRisePct,
  };
}

export function chartCandles(candles) {
  const byTime = new Map();
  (candles || []).forEach((row) => {
    const candle = {
      time: Math.floor(Number(row?.startedAt) / 1000),
      open: Number(row?.open),
      high: Number(row?.high),
      low: Number(row?.low),
      close: Number(row?.close),
      volume: Math.max(0, Number(row?.volume) || 0),
    };
    const prices = [candle.open, candle.high, candle.low, candle.close];
    if (!Number.isFinite(candle.time) || candle.time <= 0
      || prices.some((price) => !Number.isFinite(price) || price <= 0)
      || candle.high < Math.max(candle.open, candle.close)
      || candle.low > Math.min(candle.open, candle.close)) return;
    byTime.set(candle.time, candle);
  });
  return [...byTime.values()].sort((left, right) => left.time - right.time);
}

export function priceText(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  return number.toLocaleString('en-US', { maximumFractionDigits: number >= 1000 ? 2 : number >= 1 ? 4 : 8 });
}

export function percentText(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  return `${number > 0 ? '+' : ''}${number.toFixed(2)}%`;
}

export function marketRefreshOutcome(nextSeries, source, quiet, completedAt = new Date()) {
  if (nextSeries.length) {
    return {
      apply: true,
      series: nextSeries,
      exchange: source,
      updatedAt: completedAt,
    };
  }
  if (quiet) return { apply: false };
  return {
    apply: true,
    series: [],
    exchange: '',
    updatedAt: null,
  };
}

export function marketFreshnessText(updatedAt, loading) {
  if (updatedAt) return `Updated ${updatedAt.toLocaleTimeString('en-US')}`;
  return loading ? 'Loading…' : 'No recent data';
}

// A failed coin refresh cannot erase its last successfully loaded chart.
export function mergeMarketSeries(previous, next, symbols) {
  const available = new Map(previous.map(row => [row.symbol, row]));
  for (const row of next) available.set(row.symbol, row);
  return symbols.map(symbol => available.get(symbol)).filter(Boolean);
}
