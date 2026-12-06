const marginFields = [
  'coinhelm_margin_added_usdt', 'exchange_margin_added_usdt',
  'external_margin_added_usdt', 'margin_additions_confirmed', 'margin_additions_error',
];

// The fast operational poll omits history. Retain its last confirmed values only
// while the exact cycle and all local margin commands/transfers stay unchanged.
export function retainConfirmedGridMargin(next, previous) {
  if (!next?.state || next.state.run?.id !== previous?.state?.run?.id) return next;
  const symbols = next.state.symbols.map((row) => {
    const old = previous.state.symbols.find((item) => item.symbol === row.symbol);
    if (!old?.margin_additions_confirmed || row.margin_additions_confirmed !== undefined) return row;
    const same = ['cycle_number', 'cycle_generation', 'started_at', 'manual_margin_added_usdt', 'auto_margin_added_usdt', 'auto_margin_unconfirmed', 'restoration_margin_added_usdt', 'reseed_margin_added_usdt', 'feature_margin_unconfirmed']
      .every((key) => String(row[key] ?? '') === String(old[key] ?? ''));
    const allocation = (item) => JSON.stringify([
      item.budget_margin_allocation?.status, item.budget_margin_allocation?.amount_usdt,
    ]);
    if (!same || allocation(row) !== allocation(old)) return row;
    return { ...row, ...Object.fromEntries(marginFields.map((key) => [key, old[key]])) };
  });
  return { ...next, state: { ...next.state, symbols } };
}
