// read-only description for the ordinary LONG strategy dialog.
//
// PRESENTATION ONLY. Nothing here is imported by the engine or decides any trading action.
// It describes the saved row so the dialog no longer presents stale legacy flags as active
// mechanics when explicit modern automation_controls exist (financial contract,
// and the average-basis row semantics). Eligibility is described, never guaranteed
// execution. Strict booleans only: malformed or truthy non-boolean values are never "enabled".
//
// Display mirrors of backend facts (read-only, do not use as trading predicates):
//   * grid_automation.allowed / supplementary_entry_allowed -> controls regime and reseed permission;
//   * grid_sell_reseed.enabled (mode part, exchange-independent) -> reseed mode eligibility.
import { longReplenishmentHelp, replenishmentLabel } from './gridReplenishment.js';
import { gridShiftDisplayState } from './gridShiftDisplayState.js';

const AVERAGE = 'POSITION_AVERAGE';
const PAIRS = 'SOURCE_PAIRS_V1';

// Existing literals (moved unchanged from GridPage GridStrategyInfo / GridAutomationControls).
const TITLE_EARNING = 'How Grid makes money';
const TITLE_SELL = 'How is SELL determined?';
const TITLE_SHIFT = "Shift cells around the position's average entry price";
const TITLE_REENTRY = 'Repeated BUY after SELL';
const TITLE_TRAILING = 'Raise BUY orders';
const TITLE_BUDGET = 'Volume and budget';
const TITLE_PROTECTION = 'Overall TP and protection';
const MODE_UNCONFIRMED = 'The mode of this cycle has not been confirmed.';
const TEXT_EARNING = 'BUY orders buy on pullbacks; ordinary SELL orders sell the acquired quantity on rebounds. The grid step sets the spacing, and minimum profit sets the acceptable sell target after the included fees. Average entry price, fees and rounding can make the gap between open BUY and SELL orders larger than one step.';
const SELL_AVERAGE_BASIS = 'Ordinary SELL orders are priced from the current average entry price, accounting for fees and minimum profit. A higher original purchase price or an old cell target does not keep the sell price fixed. The original purchase is retained to verify quantities and fees.';
const SELL_PAIRS = "SELL refers to its confirmed BUY. The pair's target, fees and NET minimum are saved, without reference to the average of the entire position.";
const REENTRY_LEGACY_ON = 'Enabled: after an ordinary SELL is fully filled, the same quantity is allocated to a new BUY one saved grid step below the current market. The bot checks the budget, coin quantity limit, a free step above other BUY orders, and room for a future SELL before the overall TP. If conditions are not met, the cell waits.';
const REENTRY_LEGACY_OFF = 'The transfer of the released BUY to the current market is disabled in this cycle. The previous rules for reinstating a purchase apply.';
const RESEED_AVERAGE = 'When only the TP reserve remains, Grid may buy one ordinary cell within the budget and coin limit. It checks reserves for all BUY orders and fees, available USDT, position margin and space below TP. The buy uses a full FOK order at the fixed ask. SELL must be at least one grid step above the additional-buy limit and no lower than the average price plus fees and minimum profit. The TP quantity is not used. A BUY pause blocks this additional buy.';
const TRAILING_LEGACY_ON = 'Enabled: when the ordinary quantity is sold and only the overall TP reserve remains, pending BUY orders may follow the market upward while retaining the grid step and budget and quantity limits. This feature does not raise the entire ladder while coins remain unsold.';
const TRAILING_LEGACY_OFF = 'The rise of pending BUY orders following the market is disabled in this cycle.';
const TEXT_BUDGET = 'The purchased cell already takes up space in the coin limit. Selling it frees up volume for the next BUY; the number of open purchases should not be restored on top of the already purchased volume. Margin protects the position, but does not itself allow additional purchases.';
const TEXT_PROTECTION = 'Part of the purchased volume is reserved for general TP. Regular SELL orders use the rest of the volume without double selling. TP completes the cycle; SL, protective close and manual close work separately from the minimum price of a regular SELL cell. In the event of a prolonged fall, the profit of the cells may not cover the loss of the remaining position.';

const REENTRY_PAIRS = 'Unavailable in “By pairs” mode: the former move of the repeat BUY to the current market does not apply, and the old cycle flag is ignored. Ordinary replacement of filled cells under their own pair rules keeps working.';
const TRAILING_PAIRS = 'Unavailable in “By pairs” mode: the former raising of pending BUY orders after the market does not apply, and the old cycle flag is ignored.';
const SHIFT_ENABLED = 'On: the existing BUY and SELL orders of the ordinary ladder are aligned around the current position average price using the original Grid step, regardless of how many ordinary SELL orders remain. The BUY and SELL halves are checked and moved separately. The shift only moves orders that are already placed: it makes no new purchases, cancellations, margin transfers or leverage changes. Turning it on does not guarantee a move: prices, funds and limits are checked before each change. While the shift is on, ordinary ladder prices cannot be edited with the pencil. The final TP and lifebuoy pairs are not part of the ladder.';
const SHIFT_OFF = 'Off: no new order moves are started. Changes already sent are reconciled with the exchange, and prices accepted by the exchange are kept. The ordinary Grid keeps working.';
const SHIFT_PAIRS = 'Unavailable in “By pairs” mode: each SELL is bound to its own BUY, and the ladder is not moved from the position average price.';
const SHIFT_NOT_RECORDED = 'Unified automation switches are not saved for this record, so the shift state is not confirmed here.';
const CONTROLS_UNKNOWN = 'The saved automation settings are not recognized. This description does not confirm any enabled actions.';
const REENTRY_RETIRED = 'The former automatic move of the repeat BUY to the current market is retired for this coin: automation is controlled by the unified switches, and the old cycle flag has no effect. Ordinary replacement of filled cells under their own pair rules keeps working.';
const TRAILING_RETIRED = 'The former raising of pending BUY orders after the market when only the TP reserve remains is retired for this coin, and the old cycle flag has no effect. Moves already sent are reconciled with the exchange.';
const RESEED_PERMITTED = 'Allowed for this coin. This does not guarantee execution: the additional purchase starts only when one confirmed TP remains and all checks pass; otherwise the cell waits.';
const RESEED_PAIRS_NOTE = 'In “By pairs” mode the new SELL is priced from its own additional purchase with the saved step and minimum NET after fees, without recalculation from the position average and without shifting the ladder. The TP lot, budget and risk checks are kept.';
const RESEED_OFF = 'Turned off by the switch: no new additional purchases start. An operation already in progress completes its reconciliation with the exchange, and volume already bought keeps its SELL.';
const RESEED_NOT_SAVED = 'Permission is not saved for this record: no new additional purchases start.';
const RESEED_UNAVAILABLE = 'Unavailable in this cycle: the saved mode settings do not include cell replenishment, so no new additional purchases start.';

const isRecord = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const currentMessage = (state) => (isRecord(state) && typeof state.message === 'string' && state.message.trim() ? state.message : null);

// MODERN: explicit unified controls (backend: dict containing 'shift'); values count only when strictly true.
// LEGACY: no saved controls (pre-migration row). UNRECOGNIZED: anything else — never reported as enabled.
function controlsRegime(controls) {
  if (controls === null || controls === undefined) return { kind: 'LEGACY', shift: null, extraSell: null };
  if (isRecord(controls) && Object.prototype.hasOwnProperty.call(controls, 'shift')) {
    return { kind: 'MODERN', shift: controls.shift === true, extraSell: controls.extra_sell === true };
  }
  return { kind: 'UNRECOGNIZED', shift: null, extraSell: null };
}

// Saved replenishment permission is known independently of the controls regime: the installed backend
// (supplementary_entry_allowed) honours a strict boolean extra_sell in a dict even without 'shift'
// (contract.partialControlFacts). Anything other than a strict boolean is not an explicit permission.
function explicitExtraSell(controls) {
  return isRecord(controls) && typeof controls.extra_sell === 'boolean' ? controls.extra_sell : null;
}

function strategyMode(row) {
  return row?.sell_strategy === AVERAGE || row?.sell_strategy === PAIRS ? row.sell_strategy : 'UNCONFIRMED';
}

function section(key, title, state, text, details = [], now = null) {
  return { key, title, state, text, details, now };
}

/**
 * Pure, exchange-independent description of one ordinary LONG Grid row for the read-only strategy dialog.
 * Returns { mode, controls, facts, sections }. Never mutates `row`.
 */
export function describeGridStrategy(row) {
  const mode = strategyMode(row);
  const regime = controlsRegime(row?.automation_controls);
  const average = mode === AVERAGE;
  const pairs = mode === PAIRS;
  const modern = regime.kind === 'MODERN';
  const legacy = regime.kind === 'LEGACY';

  const reseedModeEligible = pairs
    ? row.partial_buy_sells_enabled === true
    : average && row.adaptive_ladder_enabled === true && row.average_sell_basis_enabled === true
      && row.partial_buy_sells_enabled === true;
  const explicitExtra = explicitExtraSell(row?.automation_controls);
  const reseedPermitted = explicitExtra !== null ? explicitExtra
    : regime.kind === 'UNRECOGNIZED' ? null
    : modern ? regime.extraSell
    : !pairs; // Legacy rows without saved controls: average keeps the established permission; pairs require one.

  // How SELL is priced. Superseding shared-flexible contract: every POSITION_AVERAGE row prices ordinary SELL from
  // the current average; the legacy average_sell_basis_enabled flag never restores source-BUY / old-target floors
  // (it still gates reseed eligibility above).
  const sell = !average && !pairs ? section('sell', TITLE_SELL, 'MODE_UNCONFIRMED', MODE_UNCONFIRMED)
    : pairs ? section('sell', TITLE_SELL, 'PAIR', SELL_PAIRS)
    : section('sell', TITLE_SELL, 'AVERAGE_BASIS', SELL_AVERAGE_BASIS);

  // Unified average-anchored shift.
  let shift;
  if (!average && !pairs) shift = section('shift', TITLE_SHIFT, 'MODE_UNCONFIRMED', MODE_UNCONFIRMED);
  else if (pairs) shift = section('shift', TITLE_SHIFT, 'UNAVAILABLE', SHIFT_PAIRS);
  else if (legacy) shift = section('shift', TITLE_SHIFT, 'NOT_RECORDED', SHIFT_NOT_RECORDED);
  else if (!modern) shift = section('shift', TITLE_SHIFT, 'UNKNOWN', CONTROLS_UNKNOWN);
  else if (regime.shift) {
    const state = gridShiftDisplayState(row);
    const message = currentMessage(state);
    shift = section('shift', TITLE_SHIFT, 'ENABLED', SHIFT_ENABLED, [],
      message ? { message, warning: state.status === 'WAITING' } : null);
  } else shift = section('shift', TITLE_SHIFT, 'OFF', SHIFT_OFF);

  // Old market-relative repeat BUY: retired under explicit modern controls.
  let reentry;
  if (!average && !pairs) reentry = section('reentry', TITLE_REENTRY, 'MODE_UNCONFIRMED', MODE_UNCONFIRMED);
  else if (modern) reentry = section('reentry', TITLE_REENTRY, 'RETIRED', REENTRY_RETIRED);
  // Backend allowed(): pairs permit only explicit extra_sell, so stale old flags never enable this here.
  else if (pairs) reentry = section('reentry', TITLE_REENTRY, 'UNAVAILABLE', REENTRY_PAIRS);
  else if (!legacy) reentry = section('reentry', TITLE_REENTRY, 'UNKNOWN', CONTROLS_UNKNOWN);
  else if (row.buy_reentry_enabled === true) {
    const message = currentMessage(row.buy_reentry_state);
    reentry = section('reentry', TITLE_REENTRY, 'ENABLED', REENTRY_LEGACY_ON, [],
      message ? { message, warning: row.buy_reentry_state.status === 'WAITING' } : null);
  } else reentry = section('reentry', TITLE_REENTRY, 'OFF', REENTRY_LEGACY_OFF);

  // TP-only cell replenishment: mode eligibility AND saved permission.
  let reseed;
  const explicitOffCapable = modern || explicitExtra !== null;
  const reseedMessage = currentMessage(row?.sell_reseed_state);
  const reseedNow = reseedModeEligible && reseedMessage
    ? { message: reseedMessage, warning: row.sell_reseed_state.status !== 'DONE' } : null;
  if (!average && !pairs) reseed = section('reseed', replenishmentLabel, 'MODE_UNCONFIRMED', MODE_UNCONFIRMED);
  else if (reseedPermitted === null) reseed = section('reseed', replenishmentLabel, 'UNKNOWN', CONTROLS_UNKNOWN);
  // An explicit OFF (modern controls or a strict boolean extra_sell on any record) is never concealed under
  // UNAVAILABLE; mode ineligibility is added as detail.
  else if (explicitOffCapable && !reseedPermitted && !reseedModeEligible) reseed = section('reseed', replenishmentLabel, 'OFF', RESEED_OFF, [RESEED_UNAVAILABLE]);
  else if (!reseedModeEligible) reseed = section('reseed', replenishmentLabel, 'UNAVAILABLE', RESEED_UNAVAILABLE);
  else if (!reseedPermitted) reseed = section('reseed', replenishmentLabel, 'OFF', explicitOffCapable ? RESEED_OFF : RESEED_NOT_SAVED, [], reseedNow);
  else if (pairs) reseed = section('reseed', replenishmentLabel, 'ENABLED', longReplenishmentHelp, [RESEED_PERMITTED, RESEED_PAIRS_NOTE], reseedNow);
  else reseed = section('reseed', replenishmentLabel, 'ENABLED', RESEED_AVERAGE, [RESEED_PERMITTED], reseedNow);

  // Old TP-only BUY trailing: retired under explicit modern controls.
  let trailing;
  if (!average && !pairs) trailing = section('trailing', TITLE_TRAILING, 'MODE_UNCONFIRMED', MODE_UNCONFIRMED);
  else if (modern) trailing = section('trailing', TITLE_TRAILING, 'RETIRED', TRAILING_RETIRED);
  else if (pairs) trailing = section('trailing', TITLE_TRAILING, 'UNAVAILABLE', TRAILING_PAIRS);
  else if (!legacy) trailing = section('trailing', TITLE_TRAILING, 'UNKNOWN', CONTROLS_UNKNOWN);
  else if (row.buy_trailing_enabled === true) {
    const message = currentMessage(row.buy_trailing_state);
    trailing = section('trailing', TITLE_TRAILING, 'ENABLED', TRAILING_LEGACY_ON, [],
      message ? { message, warning: ['UNCERTAIN', 'BLOCKED', 'WAITING_FUNDS', 'REJECTED'].includes(row.buy_trailing_state.status) } : null);
  } else trailing = section('trailing', TITLE_TRAILING, 'OFF', TRAILING_LEGACY_OFF);

  return {
    mode,
    controls: regime.kind,
    facts: { reseedModeEligible, reseedPermitted },
    sections: [
      section('earning', TITLE_EARNING, 'INFO', TEXT_EARNING),
      sell,
      shift,
      reentry,
      reseed,
      trailing,
      section('budget', TITLE_BUDGET, 'INFO', TEXT_BUDGET),
      section('protection', TITLE_PROTECTION, 'INFO', TEXT_PROTECTION),
    ],
  };
}
