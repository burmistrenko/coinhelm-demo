const LOCAL_OPEN_STATUSES = new Set(['SUBMITTED', 'NEW', 'PARTIALLY_FILLED']);

export function visibleGridOrders({
  orders = [],
  exchangeOrders = [],
  symbol,
  cycleNumber,
}) {
  const liveById = new Map(
    exchangeOrders
      .filter((row) => row?.symbol === symbol && row?.orderId)
      .map((row) => [String(row.orderId), row]),
  );

  return orders
    .filter((row) => (
      row?.symbol === symbol
      && Number(row?.cycle_number) === Number(cycleNumber)
      && typeof row?.role === 'string'
      && (row.role.startsWith('CELL_') || row.role === 'FINAL_CLOSE')
      && LOCAL_OPEN_STATUSES.has(row.status)
      && row.exchange_order_id
      && liveById.has(String(row.exchange_order_id))
    ))
    .map((row) => {
      const live = liveById.get(String(row.exchange_order_id));
      return {
        ...row,
        price: live?.price ?? row.price,
        currentPrice: live?.currentPrice,
        quantity: live?.leavesQty ?? live?.qty ?? row.quantity,
      };
    });
}

export function sortGridOrdersByPriceAscending(orders = []) {
  return [...orders].sort((left, right) => Number(left?.price) - Number(right?.price));
}

// Pair SELLs have their own journal rather than a Grid order row. Only exact
// native IDs join them to the ladder; a planned leg is never an open order.
export function gridOrdersWithPairs({ orders = [], exchangeOrders = [], pairs = [], accountId, runId, symbol, cycleNumber, cycleGeneration, takeProfitPrice }) {
  const scoped = pairs.filter((pair) => String(pair.accountId) === String(accountId)
    && String(pair.runId) === String(runId) && pair.symbol === symbol
    && Number(pair.cycleNumber) === Number(cycleNumber)
    && cycleGeneration && String(pair.cycleGeneration) === String(cycleGeneration));
  const active = new Map(visibleGridOrders({ orders, exchangeOrders, symbol, cycleNumber })
    .map((row) => [String(row.exchange_order_id), row]));
  for (const live of exchangeOrders.filter((row) => row.symbol === symbol && row.orderId)) {
    const key = { Buy: 'buyOrderId', Sell: 'sellOrderId' }[live.side];
    if (!key) continue;
    const owners = scoped.filter((pair) => pair[key] && String(pair[key]) === String(live.orderId));
    if (owners.length !== 1) continue;
    const pair = owners[0];
    const existing = active.get(String(live.orderId));
    active.set(String(live.orderId), {
      ...existing, id: existing?.id || `pair:${pair.pairId}:${live.side}`,
      symbol, side: live.side, exchange_order_id: live.orderId,
      price: live.price, currentPrice: live.currentPrice,
      quantity: live.leavesQty ?? live.qty ?? live.quantity,
      pair,
    });
  }
  // A position TP has no CELL/FINAL_CLOSE journal row. Show only the native
  // conditional TP at this cycle's saved level, never synthesize an order.
  const target = Number(takeProfitPrice);
  const protections = exchangeOrders.filter(row => row.symbol === symbol && row.orderId
    && row.initiator === 'GRID' && row.management === 'GRID_PROTECTION'
    && row.stopOrderType === 'TakeProfit' && row.side === 'Sell' && row.reduceOnly === true
    && ['UNTRIGGERED', 'NEW', 'TRIGGERED'].includes(String(row.status || '').toUpperCase())
    && Number.isFinite(target) && target > 0 && Number(row.triggerPrice) === target);
  if (protections.length === 1) {
    const live = protections[0];
    if (!active.has(String(live.orderId))) active.set(String(live.orderId), {
      id: `protection:${live.orderId}`, symbol, side: live.side,
      role: 'POSITION_TP', exchange_order_id: live.orderId,
      price: live.triggerPrice, currentPrice: live.currentPrice,
      quantity: live.leavesQty ?? live.quantity,
      fullPosition: live.closePosition === true,
      orderType: String(live.orderType).toUpperCase().includes('MARKET') ? 'Market' : live.orderType,
      status: live.status,
    });
  }
  return [...active.values()];
}

// Shared partial-fill rule (backend grid_partial_core) — one marker and one
// explanation for ordinary LONG, SHORT and Neutral working cards.
// LONG parts: SELL rows with a cumulative source endpoint smaller than a lot.
// SHORT/Neutral parts: rows created with an explicit partial source.
export function gridPartialPart(order, cellQuantity) {
  if (!order) return null;
  const quantity = Number(order.quantity);
  const lot = Number(cellQuantity);
  if (order.partial_source_id != null && order.partial_endpoint != null) {
    return { quantity: order.quantity, lot: cellQuantity ?? null, endpoint: order.partial_endpoint };
  }
  if (order.source_fill_quantity != null && order.paired_order_id != null
      && Number.isFinite(quantity) && Number.isFinite(lot) && lot > 0 && quantity < lot) {
    return { quantity: order.quantity, lot: cellQuantity, endpoint: order.source_fill_quantity };
  }
  return null;
}

export const GRID_PARTIAL_RULE_TEXT = 'Partial fill: the executed part immediately gets its own closing order at its cell boundary; the order remainder stays at its original price. Minimum profit is proportional to the part. Quantity below the exchange minimum waits until there is enough.';


// One opening-freeze rule for every Grid type (backend grid_opening_freeze):
// at <= 3% to liquidation own opening orders are frozen and stay visible; they
// return by themselves on the same levels and lot once the distance is > 5%.
export const GRID_OPENING_FREEZE_ROW_TEXT = 'Frozen · position protection';

export function gridOpeningFreezeText(state) {
  if (!state?.frozen) return null;
  return `Opening orders are frozen to protect the position: ${state.distancePct ?? '—'}% to liquidation (threshold ${state.freezePct ?? '3'}%). Closing orders, TP and SL keep working. Frozen orders are placed again automatically — on the same levels with the same lot — once the margin exceeds ${state.resumePct ?? '5'}%.`;
}

// Step 4: the freed budget of this grid moved into the position margin (once per freeze).
export function gridOpeningFreezeMarginText(state) {
  const transfer = state?.frozen ? state.marginTransfer : null;
  if (!transfer) return null;
  if (transfer.status === 'SENT') return `${transfer.amountUsdt} USDT of the grid budget has been sent to the position margin.`;
  if (transfer.status === 'NONE' && transfer.reason) return `Margin transfer: ${transfer.reason}`;
  return null;
}

// LONG keeps frozen BUYs as BUY_PAUSED journal rows (not on the exchange): show them.
export function frozenLongOrders({ orders = [], state, symbol, cycleNumber }) {
  if (!state?.frozen) return [];
  return orders.filter((row) => row?.symbol === symbol && Number(row?.cycle_number) === Number(cycleNumber)
    && row.role === 'CELL_BUY' && row.status === 'BUY_PAUSED').map((row) => ({ ...row, frozen: true }));
}

// SHORT/Neutral keep frozen openings as WAITING intents on the frozen side.
export function neutralFrozenOpening(order, run) {
  const state = run?.opening_freeze;
  if (!state?.frozen || order?.status !== 'WAITING' || order.kind !== 'CELL' || order.interval_index == null || order.side !== state.side) return false;
  return run?.plan?.gridType === 'SHORT' || Number(order.leg) % 2 === 0;
}
