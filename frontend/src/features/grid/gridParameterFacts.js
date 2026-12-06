// Read-only display facts for the ordinary LONG "Grid parameters" dialog.
// Pure display: no financial formula, no admissibility threshold, no rate
// assumption, no mutation. The only question answered here is "is a saved
// value present and well-typed?". Missing, blank, boolean, array, object or
// non-finite saved values are shown as unconfirmed; they are never coerced to 0
// or to "disabled". Any finite saved decimal (including 0 and negative values,
// e.g. signed fee rates) is shown exactly as stored — sign is never read as
// "missing". Integer validation of counts/cycle identity is structural only.
import { cycleNumberWithinLaunch, workingCycleProgress } from './gridCyclePolicy.js';

export const UNCONFIRMED = 'Unconfirmed';

const DECIMAL = /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/;
const INTEGER = /^\d+$/;

// Same output as the GridPage `money` formatter for already validated values.
const money = (value, digits = 2) => value.toLocaleString('en-US', { maximumFractionDigits: digits });

// Finite typed decimal: a finite number or a plain decimal string. No sign or
// magnitude rule. Returns null for anything that is not a stored decimal.
export function strictDecimal(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null;
  if (typeof value !== 'string') return null;
  const text = value.trim();
  if (!DECIMAL.test(text)) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : null;
}

// Structural count: nonnegative safe integer (number or digit string).
export function strictCount(value) {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value >= 0 ? value : null;
  if (typeof value !== 'string' || !INTEGER.test(value.trim())) return null;
  const number = Number(value.trim());
  return Number.isSafeInteger(number) ? number : null;
}

const absent = (value) => value === null || value === undefined;
const plainObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);

function rangeFact(row) {
  const lower = strictDecimal(row.lower_price), upper = strictDecimal(row.upper_price);
  if (lower == null && upper == null) return UNCONFIRMED;
  return `${lower == null ? UNCONFIRMED : money(lower, 8)} — ${upper == null ? UNCONFIRMED : money(upper, 8)} USDT`;
}

// Saved cycle limit: explicit null means unlimited (existing semantics); a
// missing key or malformed value is unconfirmed. Returns undefined if unknown.
// Structural count only: a stored 0 is shown as 0 (as configuredCycleProgress does).
function cycleLimit(row) {
  if (!Object.prototype.hasOwnProperty.call(row, 'cycle_limit')) return undefined;
  if (row.cycle_limit === null) return '∞';
  const limit = strictCount(row.cycle_limit);
  return limit == null ? undefined : limit;
}

function cycleFact(row) {
  // The shared cycle helper only rejects null/'' and would read true/[]/' '
  // as numbers; validate the inputs strictly before delegating to it.
  const rawValid = !absent(row.cycle_number) && strictCount(row.cycle_number) != null;
  const startValid = absent(row.cycle_start_number) || strictCount(row.cycle_start_number) != null;
  const cycle = rawValid && startValid ? cycleNumberWithinLaunch(row) : null;
  if (row.status === 'POSITION_ONLY') {
    return cycle == null ? `${UNCONFIRMED} · cycles stopped` : workingCycleProgress(row);
  }
  if (cycle == null) return UNCONFIRMED;
  const limit = cycleLimit(row);
  return `${cycle} / ${limit === undefined ? UNCONFIRMED : limit}`;
}

function cellSidesFact(config) {
  const buy = strictCount(config?.buyCells), sell = strictCount(config?.sellCells);
  if (buy == null && sell == null) return UNCONFIRMED;
  return `${buy ?? UNCONFIRMED} / ${sell ?? UNCONFIRMED}`;
}

function stopLossFact(config) {
  const enabled = config?.stopLossEnabled;
  if (typeof enabled !== 'boolean') return UNCONFIRMED;
  const stored = config.stopLossPct;
  const pct = strictDecimal(stored);
  if (enabled) return pct == null ? UNCONFIRMED : `${money(pct, 8)}%`;
  if (absent(stored)) return 'Off';
  return `Off · in settings ${pct == null ? UNCONFIRMED : `${money(pct, 8)}%`}`;
}

function feesFact(row) {
  const maker = strictDecimal(row.maker_fee_rate), taker = strictDecimal(row.taker_fee_rate);
  if (maker == null && taker == null) return UNCONFIRMED;
  const rate = (value) => value == null ? UNCONFIRMED : `${money(value * 100, 4)}%`;
  return `maker ${rate(maker)} · taker ${rate(taker)}`;
}

export function gridParameterFacts(row, { coin = '' } = {}) {
  const source = plainObject(row) ? row : {};
  const config = plainObject(source.config_override) ? source.config_override : null;
  const step = strictDecimal(source.step_pct);
  const quantity = strictDecimal(source.quantity_per_cell);
  const completed = strictCount(source.completed_cells);
  const leverage = strictDecimal(source.leverage);
  const minimumProfit = strictDecimal(source.min_net_profit_usdt);
  const buffer = strictDecimal(source.take_profit_buffer_pct);
  const restarts = strictCount(source.restart_count);
  return [
    ['Range', rangeFact(source)],
    ['Step', step == null ? UNCONFIRMED : `${money(step, 4)}%`],
    ['Cell quantity', quantity == null ? UNCONFIRMED : `${money(quantity, 8)} ${coin}`],
    ['Cycle', cycleFact(source)],
    ['Closed cells', completed ?? UNCONFIRMED],
    ['Leverage', leverage == null ? UNCONFIRMED : `${money(leverage, 2)}×`],
    ['Minimum cell profit', minimumProfit == null ? UNCONFIRMED : `${money(minimumProfit, 8)} USDT`, 'after fees'],
    ['TP buffer', buffer == null ? UNCONFIRMED : `${money(buffer, 8)}%`],
    ['BUY / SELL cells', cellSidesFact(config)],
    ['Stop Loss', stopLossFact(config)],
    ['Cycle fees', feesFact(source), 'values the cycle was calculated with'],
    ['Cycle restarts', restarts ?? UNCONFIRMED, 'how many times the cycle was restarted'],
  ];
}
