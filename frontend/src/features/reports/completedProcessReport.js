import { reportGridNet } from './analysisReports.js';
import { normalizeSymbol } from '../market/marketComparison.js';
import {
  completedGridsFeeTotals, completedGridsGrossTotal, decimalValuesTotal, filterClosedTrades,
} from './closedTradeFilters.js';

export const GRID = 'Grid';
export const CALCULATOR = 'Calculator';
const isNetAmount = (value) => /^[+-]?\d+(?:\.\d+)?$/.test(String(value ?? ''));

export function completedProcessNet(rows) {
  const trades = rows.filter((row) => !row.cancelled);
  const amounts = trades.map((row) => row.net).filter(isNetAmount);
  return {
    tradeCount: trades.length, missingNet: trades.length - amounts.length,
    net: amounts.length ? decimalValuesTotal(amounts) : null,
  };
}

export function rankCompletedCoins(rows) {
  const amountsBySymbol = new Map();
  for (const row of rows) {
    const symbol = normalizeSymbol(row.symbol);
    if (!symbol || row.cancelled || !isNetAmount(row.net)) continue;
    if (!amountsBySymbol.has(symbol)) amountsBySymbol.set(symbol, []);
    amountsBySymbol.get(symbol).push(row.net);
  }
  const ranked = [...amountsBySymbol].map(([symbol, amounts]) => ({ symbol, net: decimalValuesTotal(amounts) }))
    .filter(({ net }) => net !== '0');
  const compare = (left, right) => {
    const opposite = right.net.startsWith('-') ? right.net.slice(1) : `-${right.net}`;
    const difference = decimalValuesTotal([left.net, opposite]);
    return difference === '0' ? 0 : difference.startsWith('-') ? -1 : 1;
  };
  return {
    top: ranked.filter(({ net }) => !net.startsWith('-'))
      .sort((left, right) => compare(right, left) || left.symbol.localeCompare(right.symbol)).slice(0, 5),
    bottom: ranked.sort((left, right) => compare(left, right) || left.symbol.localeCompare(right.symbol)).slice(0, 5),
  };
}

export function completedProcessRows(gridRows, calculatorRows, processes, exchange, filters) {
  const rows = [
    ...(processes.includes(GRID) ? gridRows.map((row) => ({
      key: `grid-${row.reportAccount ? `${row.reportAccount.id}-` : ''}${row.run_id}-${row.symbol}-${row.cycle_number}`, process: GRID,
      symbol: row.symbol, closedAt: row.stopped_at, quantity: row.final_close_quantity,
      exitPrice: row.final_close_price, gross: row.gross_pnl_usdt, fees: row.fee_by_asset,
      net: reportGridNet(row, exchange), row,
    })) : []),
    ...(processes.includes(CALCULATOR) ? calculatorRows.map((row) => ({
      key: `calculator-${row.reportAccount ? `${row.reportAccount.id}-` : ''}${row.id}`, process: CALCULATOR, symbol: row.symbol,
      closedAt: row.closedAt, quantity: row.closedQuantity, entryPrice: row.entryPrice, exitPrice: row.exitPrice,
      gross: row.gross, fees: row.fees, net: row.net, cancelled: row.status === 'ENTRY_CANCELLED', row,
    })) : []),
  ];
  const timestamp = (row) => Number(row.closedAt) || Date.parse(row.closedAt) || 0;
  const shown = filterClosedTrades(rows, filters).sort((left, right) => timestamp(right) - timestamp(left));
  const trades = shown.filter((row) => !row.cancelled);
  return {
    shown, count: rows.length, ...completedProcessNet(shown),
    gross: completedGridsGrossTotal(trades.map((row) => ({ gross_pnl_usdt: row.gross }))),
    fees: completedGridsFeeTotals(trades.map((row) => ({ fee_by_asset: row.fees }))),
    symbols: [...new Set(rows.map((row) => row.symbol).filter(Boolean))].sort(),
  };
}
