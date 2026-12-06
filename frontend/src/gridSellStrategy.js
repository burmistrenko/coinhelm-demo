export const gridSellStrategies = [
  { value: 'SOURCE_PAIRS_V1', label: 'Source pairs', description: 'In a new calculation, each ordinary cell, including initial lots, has a closing target one step from its actual entry price, rounded to the exchange tick size. If fees and minimum NET do not fit within one step, entry is blocked. Overall TP and SL operate separately. Shifting toward the average entry price is unavailable. Restoration of an individual pair before TP can be enabled separately.' },
  { value: 'POSITION_AVERAGE', label: 'From average position price', description: 'Default strategy: an additional minimum price based on the average position price, saved fees and minimum NET. SELL targets move up or down with the current average while retaining the saved step, fees and minimum NET. A specially purchased SELL cell also retains its required step above the additional-buy price. This threshold applies to cell SELL orders; overall TP, SL and manual closing operate separately.' },
];
export function gridSellStrategyLabel(value) {
  return gridSellStrategies.find((item) => item.value === value)?.label ?? (value ? 'Archive strategy' : 'Strategy not recorded');
}

export function completedGridStrategyLabel(row) {
  if (row.grid_type === 'SHORT') return `SHORT Grid · ${gridSellStrategyLabel(row.sell_strategy || row.config?.closingStrategy || 'POSITION_AVERAGE')}`;
  return row.grid_type === 'NEUTRAL' ? 'Neutral Grid' : `LONG Grid · ${gridSellStrategyLabel(row.sell_strategy)}`;
}
