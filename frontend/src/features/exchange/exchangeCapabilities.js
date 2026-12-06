export function canUseTradingModules(account) {
  return ['BYBIT', 'BINANCE'].includes(account?.exchange) && account.tradingModulesAvailable !== false;
}

export function connectionNeedsAttention(account) {
  return ['key_expired', 'reconnect_required'].includes(account?.verificationStatus);
}
