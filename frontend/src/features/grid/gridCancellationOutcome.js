// DONE finishes cancellation orchestration; only native destination proof proves a sale.
export function cancellationOutcome(row) {
  const proof = row.proof || row;
  const kind = proof.destination?.kind;
  if (['SUBMITTING', 'ACCEPTED', 'UNCERTAIN'].includes(row.status)) {
    return { severity: 'warning', label: kind === 'MARKET' ? 'Sale not yet confirmed' : 'The result has not yet been confirmed' };
  }
  if (proof.routePhase === 'TP_FALLBACK') {
    return { severity: 'warning', label: kind === 'MARKET' ? 'Sale failed' : 'Transfer failed' };
  }
  if (row.status === 'REJECTED') return { severity: 'warning', label: 'Cancellation rejected' };
  if (row.status === 'SETTLED') return { severity: 'info', label: 'Original order filled' };
  if (kind === 'MARKET') {
    const filled = Number(proof.destinationExecutedQuantity);
    const remaining = Number(proof.destinationRemainingQuantity);
    if (proof.routePhase !== 'CONFIRMED' || !Number.isFinite(filled) || !Number.isFinite(remaining)) {
      return { severity: 'warning', label: 'Sale not yet confirmed' };
    }
    if (remaining > 0) return { severity: 'warning', label: filled > 0 ? 'Partially sold' : 'Sale failed' };
    if (filled > 0) return { severity: 'success', label: 'Sale completed' };
    return { severity: 'warning', label: 'Sale failed' };
  }
  if (kind === 'SELL') return { severity: 'info', label: proof.routePhase === 'CONFIRMED' ? 'Remaining quantity reallocated to SELL' : 'The transfer has not yet been confirmed' };
  return { severity: 'info', label: 'Order canceled' };
}
