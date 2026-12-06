const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;

const finitePositive = (value) => {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
};

function nearestPrice(candles, targetMs) {
  const points = [];
  for (const candle of candles || []) {
    const startedAt = Number(candle?.startedAt);
    const open = finitePositive(candle?.open);
    if (!Number.isFinite(startedAt)) continue;
    if (open != null) points.push({ at: startedAt, price: open });
  }
  if (!points.length) return null;
  return points.reduce((best, point) => (
    Math.abs(point.at - targetMs) < Math.abs(best.at - targetMs) ? point : best
  )).price;
}

function percentMove(current, basis) {
  return current != null && basis != null ? ((current / basis) - 1) * 100 : null;
}

export function calculatorMarketSnapshot(minuteCandles, hourlyCandles, nowMs = Date.now()) {
  const latest = (minuteCandles || []).at(-1);
  const current = finitePositive(latest?.close);
  if (current == null) return null;
  const minuteBasis = nearestPrice(minuteCandles, nowMs - MINUTE_MS);
  const fiveMinuteBasis = nearestPrice(minuteCandles, nowMs - 5 * MINUTE_MS);
  const fourHourBasis = nearestPrice(minuteCandles, nowMs - 4 * HOUR_MS);
  const dayBasis = nearestPrice(hourlyCandles, nowMs - 24 * HOUR_MS);
  return {
    price: current,
    observedAt: Number(latest.startedAt),
    changes: {
      minute: percentMove(current, minuteBasis),
      fiveMinutes: percentMove(current, fiveMinuteBasis),
      fourHours: percentMove(current, fourHourBasis),
      day: percentMove(current, dayBasis),
    },
    typicalHourPct: averageAbsoluteCandleMove(hourlyCandles),
  };
}

export function averageAbsoluteCandleMove(candles) {
  const values = (candles || []).map((candle) => {
    const open = finitePositive(candle?.open);
    const close = finitePositive(candle?.close);
    return open != null && close != null ? Math.abs((close / open) - 1) * 100 : null;
  }).filter((value) => value != null);
  return values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
}
