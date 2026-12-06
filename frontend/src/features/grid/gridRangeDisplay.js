// Display geometry only: no changes to planner levels, TP or admission.
const positive = value => value != null && String(value).trim() !== ''
  && Number.isFinite(Number(value)) && Number(value) > 0 ? Number(value) : null;
const cells = value => positive(value) != null && Number.isInteger(Number(value)) ? Number(value) : null;

export function draftGridRange(draft = {}, gridType = 'LONG') {
  const step = positive(draft.stepPct);
  const buy = cells(gridType === 'NEUTRAL' ? draft.cellsPerSide : draft.buyCells);
  const sell = cells(gridType === 'NEUTRAL' ? draft.cellsPerSide : draft.sellCells);
  if (step == null || buy == null || sell == null) return null;
  const downPct = step * (buy - Number(gridType === 'SHORT'));
  const upPct = step * (sell - Number(gridType === 'LONG'));
  if (downPct >= 100) return null;
  return { downPct, upPct, widthPct: downPct + upPct };
}

export function plannedGridRange(plan = {}, gridType = plan.gridType || 'LONG') {
  const prices = plan.prices;
  const center = positive(gridType === 'LONG' ? plan.centerPrice
    : gridType === 'SHORT' ? plan.entryReference
    : prices?.[plan.config?.cellsPerSide]);
  const lower = positive(gridType === 'LONG' ? plan.lowerPrice : prices?.[0]);
  const upper = positive(gridType === 'LONG' ? plan.upperPrice : prices?.at(-1));
  if (center == null || lower == null || upper == null || lower > center || upper < center || lower >= upper) return null;
  return { downPct: (center - lower) / center * 100,
    upPct: (upper - center) / center * 100, widthPct: (upper - lower) / center * 100 };
}
