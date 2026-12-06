export const gridTpEdgePolicy = plan => plan?.tpReferencePolicy === 'LAST_CLOSING_ORDER_V1';
export function gridTpEdge(run) {
  if (!gridTpEdgePolicy(run.plan)) return null;
  return run.plan.gridType === 'SHORT' ? run.plan.takeProfitReferencePrice
    : run.plan.prices?.[Number(run.snapshot?.signedQuantity)>0 ? run.plan.prices.length-1 : 0];
}
export const gridTpHelp = 'TP is the final order, the specified percentage above the highest SELL or below the lowest BUY. Leave blank for a 0.5% offset. Prices are rounded to the exchange tick size.';
