const finite = (value) => {
  if (value == null || value === '') return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};

export function percentDistance(fromRaw, toRaw) {
  const from = finite(fromRaw);
  const to = finite(toRaw);
  return from != null && from > 0 && to != null ? Math.abs(to - from) / from * 100 : null;
}

export function estimateMarketExecution(orderbook, direction, quantityRaw) {
  const quantity = finite(quantityRaw);
  const levels = direction === 'LONG' ? orderbook?.asks : orderbook?.bids;
  if (!(quantity > 0) || !Array.isArray(levels) || !levels.length) return null;
  let remaining = quantity;
  let cost = 0;
  let filled = 0;
  const best = finite(levels[0]?.[0]);
  for (const level of levels) {
    const price = finite(level?.[0]);
    const available = finite(level?.[1]);
    if (!(price > 0) || !(available > 0)) continue;
    const take = Math.min(remaining, available);
    cost += take * price;
    filled += take;
    remaining -= take;
    if (remaining <= 1e-12) break;
  }
  if (!(filled > 0) || !(best > 0)) return null;
  const vwap = cost / filled;
  const sign = direction === 'LONG' ? 1 : -1;
  return {
    complete: remaining <= 1e-12,
    filledQuantity: filled,
    vwap,
    slippagePct: sign * (vwap / best - 1) * 100,
  };
}

export function liveOrderPreview(form, context) {
  const market = context?.market || {};
  const reference = form.orderKind === 'LIMIT'
    ? finite(form.entryPrice)
    : finite(form.direction === 'LONG' ? market.ask1Price : market.bid1Price);
  const margin = finite(form.marginUsdt);
  const leverage = finite(form.leverage);
  const takeProfitPct = finite(form.takeProfitPct);
  const stopLossPct = finite(form.stopLossPct);
  const notional = margin != null && leverage != null ? margin * leverage : null;
  const quantity = notional != null && reference > 0 ? notional / reference : null;
  const direction = form.direction === 'SHORT' ? -1 : 1;
  const takeProfitPrice = reference > 0 && takeProfitPct > 0
    ? reference * (1 + direction * takeProfitPct / 100)
    : null;
  const stopLossPrice = reference > 0 && stopLossPct > 0
    ? reference * (1 - direction * stopLossPct / 100)
    : null;
  return {
    reference,
    notional,
    quantity,
    takeProfitPrice,
    stopLossPrice,
    takeProfitDistancePct: takeProfitPct > 0 ? takeProfitPct : null,
    stopLossDistancePct: stopLossPct > 0 ? stopLossPct : null,
    execution: form.orderKind === 'MARKET'
      ? estimateMarketExecution(context?.orderbook, form.direction, quantity)
      : null,
  };
}

export function fundingMeaning(direction, rateRaw) {
  const rate = finite(rateRaw);
  if (rate == null || rate === 0) return 'no payment is calculated from the current data: the rate is zero or unavailable';
  const pays = (direction === 'LONG' && rate > 0) || (direction === 'SHORT' && rate < 0);
  return pays ? 'If the current rate stays unchanged, you pay funding' : 'If the current rate stays unchanged, you receive funding';
}

export function rangePositionPct(priceRaw, lowRaw, highRaw) {
  const price = finite(priceRaw);
  const low = finite(lowRaw);
  const high = finite(highRaw);
  return price != null && low != null && high != null && high > low
    ? (price - low) / (high - low) * 100
    : null;
}

export function humanTradeSummary(quote, typicalFourHoursPct = null) {
  if (!quote?.economics || !quote?.facts) return [];
  const e = quote.economics;
  const input = quote.inputs || {};
  const lines = [
    `${input.direction === 'SHORT' ? 'Sell' : 'Buy'} ${input.symbol}: estimated entry ${eText(quote.facts.entryPrice)} USDT, notional ${eText(e.notional)} USDT with margin ${eText(e.margin)} USDT.`,
    ...(quote.facts.stopLossEnabled === false
      ? ['Stop Loss is not set: there is no automatic exit to limit losses; loss at SL and the reward-to-risk ratio have not been calculated.']
      : [`If Stop Loss is triggered, the planned result is −${eText(e.plannedLossAtStopLoss)} USDT${e.riskPctOfEquity != null ? ` (${eText(e.riskPctOfEquity)}% USDT Equity)` : ''}.`]),
    `If Take Profit is triggered, the result after the costs included in the calculation is ${eText(e.netAtTakeProfit)} USDT${quote.facts.stopLossEnabled === false ? '' : `; reward-to-risk ratio ${eText(e.riskReward)}`}.`,
    quote.facts.stopLossEnabled === false
      ? `Distance to TP: ${eText(e.takeProfitDistancePct)}%.`
      : `Distance to TP: ${eText(e.takeProfitDistancePct)}%; distance to SL: ${eText(e.stopLossDistancePct)}%.`,
    `Break-even price with fees and funding reserve taken into account: ${eText(e.breakEvenPrice)} USDT.`,
    `${eText(e.capitalReserved)} USDT${e.availableAfterOrder != null ? `, approximately ${eText(e.availableAfterOrder)} USDT will remain available` : ''} will be reserved.`,
  ];
  const typical = finite(typicalFourHoursPct);
  const slDistance = finite(e.stopLossDistancePct);
  if (typical != null && typical > 0 && slDistance != null) {
    lines.push(`The distance to SL is ${eText(slDistance / typical)} times the average absolute price movement of a 4-hour candle over the last 7 days.`);
  }
  if (quote.blockers?.length) lines.push('The order cannot be submitted at this time: blocking reasons are listed below.');
  else lines.push('The calculation passed without blocking errors. Check the direction, TP and SL again before submitting.');
  return lines;
}

function eText(value) {
  const parsed = finite(value);
  return parsed == null ? '—' : new Intl.NumberFormat('en-US', { maximumFractionDigits: 4 }).format(parsed);
}
