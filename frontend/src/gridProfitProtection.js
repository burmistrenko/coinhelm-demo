export function withGridStopLoss(draft, enabled) {
  const stopLossEnabled = Boolean(enabled);
  return {
    ...draft,
    stopLossEnabled,
    sessionProfitProtectionEnabled: stopLossEnabled
      ? Boolean(draft.sessionProfitProtectionEnabled)
      : false,
  };
}
