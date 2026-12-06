import { coinName } from './marketComparison.js';

export function marketCandleFailure(symbol, error, empty = false) {
  const unavailable = /symbol (?:is )?invalid|invalid symbol/i.test(String(error?.message || ''));
  return {
    symbol,
    retryable: !unavailable,
    message: unavailable
      ? `${coinName(symbol)} / USDT: The exchange does not support this ticker for perpetual contracts. Check the name of the coin or remove it from the chart.`
      : empty
        ? `${coinName(symbol)} / USDT: the exchange did not return candles for the selected period. Try another period or download again.`
        : `${coinName(symbol)}/USDT: Failed to load candles. Retry the download; if the error persists, try again later.`,
  };
}
