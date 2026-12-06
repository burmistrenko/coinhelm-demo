import { formatPositionPrice, formatPositionPriceChange } from '../dashboard/dashboardDisplay.js';
const valid = value => value != null && String(value).trim() !== '' && Number.isFinite(Number(value)) && Number(value) > 0;
const price = value => valid(value) ? `${formatPositionPrice(value)} USDT` : '—';

export function markPriceRelation(reference, mark) {
  if (!valid(reference) || !valid(mark)) return '—';
  return formatPositionPriceChange(reference, mark);
}

export function positionPriceColor(reference, mark, side) {
  if (!valid(reference) || !valid(mark)) return 'text.secondary';
  const movement = Number(mark) - Number(reference);
  if (formatPositionPriceChange(reference, mark) === '0%') return 'text.primary';
  const direction = String(side || '').toUpperCase();
  if (!['BUY', 'LONG', 'SELL', 'SHORT'].includes(direction)) return 'text.primary';
  const favorable = ['SELL', 'SHORT'].includes(direction) ? movement < 0 : movement > 0;
  return favorable ? 'success.main' : 'error.main';
}

// Center is useful for a flat-start Neutral strategy. Directional/retained
// position cards compare Mark with the current native position average only.
export function positionPriceFacts({mark, average, neutral = false, center, side}) {
  return [
    ['Mark Price', price(mark)],
    ['Average position price', price(average)],
    ['Mark relative to the position price', markPriceRelation(average, mark), positionPriceColor(average, mark, side)],
    ...(neutral ? [
      ['Neutral grid center', price(center)],
      ['Mark relative to center', markPriceRelation(center, mark), 'text.primary'],
    ] : []),
  ];
}
