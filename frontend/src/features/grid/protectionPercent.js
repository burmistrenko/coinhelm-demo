function fraction(value) {
  const text = String(value ?? '').trim();
  if (!/^\d+(\.\d+)?$/.test(text)) throw new Error('Enter a non-negative percentage.');
  const [whole, tail = ''] = text.split('.');
  return [BigInt(whole + tail), 10n ** BigInt(tail.length)];
}

export function protectionPrice(position, field, percent) {
  const [a, ad] = fraction(position.averagePrice);
  const [p, pd] = fraction(percent);
  const [t, td] = fraction(position.tickSize);
  if (a <= 0n || t <= 0n || !['LONG', 'SHORT'].includes(position.direction)) throw new Error('Entry price or exchange tick size is unavailable.');
  if (field === 'stopLoss' && p === 0n) return '0';
  if (field === 'takeProfit' && p === 0n) throw new Error('Take Profit must be greater than 0%.');
  const sign = (position.direction === 'LONG') === (field === 'takeProfit') ? 1n : -1n;
  const numerator = a * (100n * pd + sign * p) * td;
  const denominator = ad * 100n * pd * t;
  if (numerator <= 0n) throw new Error('The percentage gives a non-positive price.');
  // Match the backend protection_prices: ceil for LONG, floor for SHORT.
  const ticks = position.direction === 'LONG' ? (numerator + denominator - 1n) / denominator : numerator / denominator;
  const units = ticks * t;
  if (units <= 0n) throw new Error('The level price is below the exchange tick size.');
  const digits = td.toString().length - 1;
  const raw = units.toString().padStart(digits + 1, '0');
  return digits ? `${raw.slice(0, -digits)}.${raw.slice(-digits)}` : raw;
}

export function protectionPercentDraft(position) {
  return Object.fromEntries(['takeProfit', 'stopLoss'].map(field => {
    const price = Number(position[field]);
    if (!price) return [field, field === 'stopLoss' ? '0' : ''];
    const original = position[field === 'takeProfit' ? 'originalTakeProfitPct' : 'originalStopLossPct'];
    if (original != null && !position.protectionOverrides?.includes(field)) {
      try { if (Number(protectionPrice(position, field, original)) === price) return [field, String(original)]; } catch {}
    }
    const sign = (position.direction === 'LONG') === (field === 'takeProfit') ? 1 : -1;
    const percent = (price / Number(position.averagePrice) - 1) * 100 * sign;
    return [field, Number.isFinite(percent) && percent >= 0 ? String(Number(percent.toFixed(8))) : ''];
  }));
}

export function protectionPercentChanges(position, draft, initial) {
  const prices = {};
  try {
    for (const field of ['takeProfit', 'stopLoss']) {
      prices[field] = draft[field] === initial[field] ? String(position[field] || '0')
        : protectionPrice(position, field, draft[field]);
    }
    return { prices, error: '' };
  } catch (error) { return { prices, error: error.message }; }
}

export function protectionTakeProfitEstimate(position, takeProfit) {
  const values = [position.quantity, position.averagePrice, takeProfit,
    position.estimatedEntryFeeUsdt, position.makerFeeRate];
  if (values.some(value => value == null || String(value).trim() === '' || !Number.isFinite(Number(value)))) return null;
  const [quantity, entry, exit, entryFee, maker] = values.map(Number);
  if (quantity <= 0 || entry <= 0 || exit <= 0 || !['LONG', 'SHORT'].includes(position.direction)) return null;
  const gross = (exit - entry) * quantity * (position.direction === 'LONG' ? 1 : -1);
  const exitFee = exit * quantity * maker;
  const net = gross - entryFee - exitFee;
  return [gross, exitFee, net].every(Number.isFinite) ? { gross, entryFee, exitFee, net } : null;
}

export function protectionRoundedUnchanged(position, draft, initial, prices) {
  return ['takeProfit', 'stopLoss'].filter(field => draft[field] !== initial[field]
    && draft[field] !== '' && prices[field] != null
    && Number(prices[field]) === Number(position[field] || 0));
}
