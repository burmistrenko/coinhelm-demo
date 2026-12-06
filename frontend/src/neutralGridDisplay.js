import { GRID_OPENING_FREEZE_ROW_TEXT, gridOpeningFreezeText, neutralFrozenOpening } from './gridOrderDisplay.js';
// The fixed center is an exact saved ladder level, never the current Mark or average entry.
export function neutralGridCenter(plan) {
  const prices = plan?.prices;
  const short = plan?.gridType === 'SHORT';
  const cells = short ? plan.centerIndex : plan?.config?.cellsPerSide;
  const upperCells = short ? plan.config?.sellCells : cells;
  if (!Array.isArray(prices) || !Number.isInteger(cells) || cells < 1 || !Number.isInteger(upperCells)
      || upperCells < 1 || prices.length !== cells + upperCells + 1 || (short && plan.config?.buyCells !== cells)) return null;
  const center = prices[cells];
  return center != null && String(center).trim() !== '' && Number.isFinite(Number(center)) && Number(center) > 0 ? center : null;
}

export function neutralOrderRemaining(order) {
  if (order?.quantity == null || order?.executed_quantity == null || String(order.quantity).trim() === '' || String(order.executed_quantity).trim() === '') return null;
  const total = Number(order.quantity), filled = Number(order.executed_quantity);
  return Number.isFinite(total) && Number.isFinite(filled) && total > 0 && filled >= 0 && filled <= total ? total - filled : null;
}


export function neutralOrderWaitingReason(order,run) {
  if(order?.status!=='WAITING')return null;
  if(neutralFrozenOpening(order,run))return GRID_OPENING_FREEZE_ROW_TEXT;
  if(run?.status==='ERROR')return 'Placement stopped · verification needed';
  const closing=run?.plan?.gridType==='SHORT'&&order.side==='Buy';
  if(closing)return 'Preparing a closing order';
  if(!run?.cycle_risk_budget_enabled)return 'Awaiting placement';
  const state=run.cycle_risk_state||{};
  if(state.status==='WAITING_CLOSING')return 'Placing closing BUY orders first';
  if(state.status==='BLOCKED')return 'Opening suspended';
  if(state.deferredCode==='REALLOCATION'&&!state.allowedIntervals?.includes(order.interval_index))return 'Waiting for available reserves';
  if(state.deferredCode==='EDGE_3'&&!state.allowedIntervals?.includes(order.interval_index))return 'Stopped by 3% protection';
  if(state.deferredReason&&!state.allowedIntervals?.includes(order.interval_index))return 'Queued';
  if(state.status==='READY'&&state.allowedIntervals?.includes(order.interval_index))return 'Preparing a sell order';
  if(['READY','ADMITTING'].includes(state.status))return 'Waiting for available budget';
  return 'Checking the possibility of opening';
}

export function shortClosingCoverage(run, orders) {
  const state=run?.snapshot;
  if(run?.plan?.gridType!=='SHORT'||!state?.ordersReconciled||!Array.isArray(state.nativeOpenOrderIds))return null;
  const ids=new Set(state.nativeOpenOrderIds.map(String));
  let cells=0,tp=0;
  for(const order of orders||[]){
    if(order.side!=='Buy'||order.status!=='OPEN'||!ids.has(String(order.exchange_order_id)))continue;
    const qty=neutralOrderRemaining(order);
    if(qty==null)return null;
    if(order.kind==='CELL')cells+=qty;
    if(order.kind==='TP')tp+=qty;
  }
  const size=Number(state.position?.size);
  if(!Number.isFinite(size)||size<0||cells+tp>size)return null;
  return {cells,tp,waiting:Math.max(0,size-cells-tp),size};
}

export function neutralOrderWaitingDetail(order,run) {
  if(order?.status!=='WAITING')return null;
  if(neutralFrozenOpening(order,run))return gridOpeningFreezeText(run.opening_freeze);
  if(run?.status==='ERROR')return run.error_text || 'The cycle stopped due to an error. The order has not yet been placed.';
  if(run?.plan?.gridType==='SHORT'&&order.side==='Sell') {
    const state=run.cycle_risk_state||{};
    return state.status==='READY'&&state.allowedIntervals?.includes(order.interval_index) ? order.proof?.waitingReason||null : null;
  }
  if(run?.plan?.gridType==='SHORT'&&order.side==='Buy')return order.proof?.waitingReason || 'We check the safe closing BUY price before placing.';
  return order.proof?.waitingReason || run?.cycle_risk_state?.deferredReason ||
    (run?.cycle_risk_state?.status==='BLOCKED' ? run.cycle_risk_state.message : null);
}

export function neutralNativeTp(run, orders) {
  const state=run?.snapshot;
  if(!state?.ordersReconciled || !Array.isArray(state.nativeOpenOrderIds))return null;
  const ids=new Set(state.nativeOpenOrderIds.map(String));
  const tp=(orders||[]).filter(o=>o.kind==='TP'&&o.status==='OPEN'&&ids.has(String(o.exchange_order_id)));
  if(tp.length!==1 || !(Number(tp[0].price)>0))return null;
  const quantity=neutralOrderRemaining(tp[0]);
  return quantity>0 ? {price:tp[0].price,quantity} : null;
}

export function shortSellIsPendingPrice(order,run) {
  return run?.plan?.gridType==='SHORT'&&order?.side==='Sell'&&order?.status==='WAITING'&&!neutralFrozenOpening(order,run);
}

export function shortClosingIsPendingPrice(order,run) {
  return run?.plan?.gridType==='SHORT'&&order?.kind==='CELL'&&order?.side==='Buy'&&order?.status==='WAITING';
}
