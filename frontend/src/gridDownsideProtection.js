export function downsideProtectionStatus(row) {
  const state = row?.downside_protection_state;
  if (!row?.downside_protection_enabled) return '';
  if (row.status === 'RESTARTING' && row.close_method === 'GRID_DOWNSIDE_PROTECTION') {
    return state?.status === 'WAITING_NET' ? 'Protective close: awaiting an acceptable price for the full quantity.' : 'Protective close: reconciling fills and the remaining position.';
  }
  return {
    WAITING_PRICE: 'Protection is waiting for a decrease 2 steps below the lower BUY.',
    WAITING_BUYS: 'The protection is waiting for confirmation of BUY execution.',
    WAITING_NET: 'The price threshold has been reached. There is no closing price with the required positive result yet.',
    UNCONFIRMED: 'Protection is awaiting confirmed data. ' + (state?.message || ''),
    READY: 'The conditions for protective closure have been met.',
    CLOSING: 'Protective closing is in progress.',
  }[state?.status] || 'Protection is enabled, verification is pending.';
}
