// Pure display facts for the read-only GridPositionBuildFacts block (rendered in
// the LONG quote PlanCard and in the PARAMETERS dialog). No trade, settings or
// calculation behaviour; no thresholds. Only distinguishes stored values from
// unknown ones:
// - unknown/unsupported positionBuildStart never claims "flat";
// - known FLAT shows 0 start cells; known SEEDED stays labelled seeded even when
//   its cell count is absent (then the count is unconfirmed);
// - missing/malformed quantity, cell, ladder-cell count and maximum position
//   show the existing unconfirmed label instead of '—', blank or a fabricated 0.
// Alias precedence is unchanged: the first non-null alias is the stored value
// and is validated; a malformed first alias does not fall through to another.
import { UNCONFIRMED, strictCount, strictDecimal } from './gridParameterFacts.js';

export { UNCONFIRMED };

const plainObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const firstPresent = (...values) => values.find((value) => value !== null && value !== undefined);

// Displays the stored decimal as stored (no rounding, sign or magnitude rule).
function decimalText(value) {
  if (strictDecimal(value) == null) return UNCONFIRMED;
  return typeof value === 'string' ? value.trim() : String(value);
}

const countValue = (value) => strictCount(value) ?? UNCONFIRMED;

export function gridPositionBuildDisplay(plan) {
  if (!plainObject(plan)) return null;
  // Same alias chain as before; a non-object result renders nothing, as before.
  const config = plan.geometry_parameters || plan.geometryParameters || plan.config || plan;
  if (!plainObject(config) || config.positionBuildMode !== 'GRADUAL') return null;
  const short = plan.gridType === 'SHORT';
  const start = config.positionBuildStart;
  const startLabel = start === 'SEEDED' ? 'with an initial position'
    : start === 'FLAT' ? 'without an initial position' : UNCONFIRMED;
  const cells = start === 'FLAT' ? 0 : start === 'SEEDED' ? countValue(config.initialPositionCells) : UNCONFIRMED;
  return {
    startLabel,
    cells,
    quantity: decimalText(firstPresent(plan.entryQuantity, plan.initialMarketQty, plan.initial_market_quantity)),
    cell: decimalText(firstPresent(plan.quantity, plan.qtyPerCell, plan.quantity_per_cell)),
    opening: short ? 'SELL' : 'BUY',
    ladderCells: countValue(short ? config.sellCells : config.buyCells),
    maximum: decimalText(firstPresent(plan.maxPositionQty, plan.maximumPositionQty)),
  };
}
