export function directedBudgetFacts(plan, direction = 'LONG') {
  if (plan?.legacyInventoryPreserved) return [];
  const split = plan?.budgetSplit;
  if (!split) return [];
  const fmt = (v) => Number(v).toLocaleString('en-US', { maximumFractionDigits: 2, minimumFractionDigits: 2 });
  const progressive = split.allocationPolicy === 'PROGRESSIVE_WINDOW_V1';
  const reserve = split.policy === 'RESERVE_THEN_EQUAL_SIDES_V1' ? [
    [progressive ? 'Planned reserve for calculating cell quantity' : 'Planned liquidation protection reserve · separate from trading funds', `${fmt(split.liquidationReserveUsdt)} USDT`],
    [progressive ? 'Trading limit after planned reserve' : 'After reserves · allocated to both sides', `${fmt(split.tradingBudgetUsdt)} USDT`],
  ] : [];
  return [...reserve,
    ...(progressive ? [['Collateral allocation', 'Gradually within the budget window'], ['Full planned reserve upfront', 'Not transferred']] : []),
    [reserve.length ? 'Initial position · 50% of funds remaining after reserves' : 'Initial position limit · 50%', `${fmt(split.positionBudgetUsdt)} USDT`],
    [`${reserve.length ? 'Additional' : 'Reserve for additional'} ${direction === 'SHORT' ? 'SELL' : 'BUY'} · 50%${reserve.length ? ' after reserve' : ''}`, `${fmt(split.openingBudgetUsdt)} USDT`],
    ...(reserve.length ? [['Unallocated due to rounding and the shared cell lot size', `${fmt(split.unallocatedTradingUsdt)} USDT`]] : []),
  ];
}
