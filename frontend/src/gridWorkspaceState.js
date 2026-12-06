// Read-only snapshots, scoped to this signed-in browser tab and account.
// Quotes, dialogs, commands and mutation state are deliberately never restored.
const workspaces = new Map();
export function workingEconomicsRefreshing(symbol, economics) {
  const expected = [...new Set([...(symbol.orders || []).filter(o => o.role === 'CELL_SELL'
    && String(o.status || '').startsWith('FILLED') && o.exchange_order_id)
    .map(o => String(o.exchange_order_id)), ...(economics?.lifebuoy_closed_order_ids || []).map(String)])].sort();
  const confirmed = [...new Set((economics?.closed_order_ids || []).map(String))].sort();
  return expected.length > 0 && JSON.stringify(expected) !== JSON.stringify(confirmed);
}
export function readGridWorkspace(accountId) { return workspaces.get(accountId) || {}; }
export function saveGridWorkspace(accountId, snapshot) { workspaces.set(accountId, { ...readGridWorkspace(accountId), ...snapshot }); }
export function clearGridWorkspaces() { workspaces.clear(); }
export function retainWorkingEconomics(next = [], previous = []) {
  const old = new Map(previous.map(row => [`${row.run_id}:${row.symbol}:${row.cycle_number}`, row]));
  return next.map(row => {
    const saved = old.get(`${row.run_id}:${row.symbol}:${row.cycle_number}`);
    if (row.net_pnl_market_usdt != null || row.market_pnl_status !== 'LOADING'
      || saved?.net_pnl_market_usdt == null || !row.closed_order_ids
      || JSON.stringify(row.closed_order_ids) !== JSON.stringify(saved.closed_order_ids)) return row;
    return { ...saved, ...row, gross_pnl_usdt: saved.gross_pnl_usdt,
      fee_by_asset: saved.fee_by_asset, net_pnl_market_usdt: saved.net_pnl_market_usdt,
      market_pnl_status: 'REFRESHING' };
  });
}
