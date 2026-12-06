// Different cost bases must never be added together in the browser.
import { formatPositionPrice } from '../dashboard/dashboardDisplay.js';

export function gridEconomicsKey(row) {
  return `${row.run_id}:${row.symbol}:${row.cycle_number}:${row.cycle_generation}`;
}

const cycleGeneration = x => typeof x === 'string' && x.trim() !== '' ? x : null;

// Ordinary (LONG) working-row accounting, only when it belongs to the row's current
// cycle generation. Missing, empty, non-string or mismatched generations fail closed
// (null), including when both sides are missing. Every display of ordinary-row
// accounting (values, messages, fee marks) must go through this guard.
// SHORT/Neutral consumers use their own identity scoping and do not call this.
export function currentGridAccounting(row) {
  const a = row?.accounting;
  if (!a || typeof a !== 'object') return null;
  const rowGeneration = cycleGeneration(row.cycle_generation);
  const accountingGeneration = cycleGeneration(a.cycleGeneration);
  return rowGeneration !== null && rowGeneration === accountingGeneration ? a : null;
}

export function gridEconomicsValues(row) {
  const a = currentGridAccounting(row);
  const confirmed = a && ['EXCHANGE_GROSS_UNCONFIRMED', 'RECONCILED'].includes(a.status);
  if (a?.status === 'READY') {
    return { total: value(a.totalNetUsdt), funding: value(a.fundingUsdt),
      asOf: a.asOfMs, mark: a.markPrice, fees: value(a.feesUsdt) };
  }
  return {
    pairGross: confirmed ? value(a.gridPairsGrossUsdt) : null,
    pairNet: confirmed ? value(a.gridPairsNetMarketUsdt) : null,
    pairFees: confirmed ? a.gridPairsFeesByAsset : null,
    total: confirmed && a.totalStatus === 'READY' ? value(a.totalCycleNetUsdt) : null,
    funding: confirmed && a.fundingStatus === 'API_SNAPSHOT_CONFIRMED' ? value(a.fundingUsdt) : null,
    asOf: confirmed ? a.asOfMs : null,
    mark: confirmed ? a.markPrice : null,
  };
}

const value = x => x != null && String(x).trim() !== '' && Number.isFinite(Number(x)) ? x : null;

export function gridMarkRows({ total, asOf, mark }, money, color, pending = 'Unconfirmed') {
  return [
    ['Total cycle result · at Mark Price', total == null ? pending : money(total), color(total)],
    ...(total != null && asOf ? [['Reconciliation of the result',
      `${new Date(asOf).toLocaleTimeString('en-US')} · Mark ${formatPositionPrice(mark)}`]] : []),
  ];
}

export function gridEconomicsMessages(accounting) {
  return [accounting?.message, accounting?.closedMessage, accounting?.feeMessage, accounting?.fundingMessage]
    .filter(Boolean);
}
