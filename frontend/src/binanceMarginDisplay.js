export function mergeMarginItems(current, incoming) {
  const bySymbol = new Map(current.map((item) => [item.symbol, item]));
  for (const item of incoming) bySymbol.set(item.symbol, item);
  return [...bySymbol.values()].sort((a, b) => a.symbol.localeCompare(b.symbol));
}
