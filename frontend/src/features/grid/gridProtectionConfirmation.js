// Confirmation only: no writes or guessed exchange facts belong here.
const exact = value => {
  const match = String(value ?? '').trim().match(/^([+-]?)(\d+)(?:\.(\d*))?(?:e([+-]?\d+))?$/i);
  if (!match) return null;
  let digits = (match[2] + (match[3] || '')).replace(/^0+/, '');
  if (!digits) return '0';
  let exponent = Number(match[4] || 0) - (match[3] || '').length;
  if (!Number.isSafeInteger(exponent)) return null;
  while (digits.endsWith('0')) { digits = digits.slice(0, -1); exponent++; }
  return `${match[1] === '-' ? '-' : ''}${digits}e${exponent}`;
};
const same = (a,b) => exact(a) != null && exact(a) === exact(b);
const positive = value => Number.isFinite(Number(value)) && Number(value) > 0;
const waiting = text => ({phase:'VERIFYING',severity:'info',text});
export function gridProtectionConfirmation(edit, item, completedScope) {
  const prefix = `${edit.symbol}: `;
  const run = item?.run;
  if (!run || String(run.id) !== String(edit.runId)) {
    const stop=completedScope?.lastProtectionStop;
    if (completedScope?.accountId===edit.accountId && String(stop?.id)===String(edit.runId) && stop?.protection_trigger?.reason==='TAKE_PROFIT' && stop.protection_trigger.source==='NATIVE_POSTONLY') return {phase:'FILLED',severity:'success',text:prefix+'exchange TP is executed, the cycle is completed. The result is available in the report.'};
    return {phase:'UNKNOWN',severity:'warning',text:prefix+'the grid is no longer found among the active ones. The TP change has not been separately confirmed; check the summary in the report.'};
  }
  if (String(run.exchange_connection_id) !== String(edit.accountId)) return {phase:'VERIFYING',severity:'warning',text:prefix+'could not confirm which account the data belongs to. Reconciliation continues.'};
  const revision=Number(run.protection_revision);
  if (revision > edit.targetRevision) return {phase:'SUPERSEDED',severity:'warning',text:prefix+'The security settings have been changed again. We cannot confirm the result of the previous attempt; check current TP.'};
  if (revision !== edit.targetRevision) return waiting(prefix+'awaiting application of the saved TP/SL version.');
  const snapshot=run.snapshot || {}, proof=run.cycle_tp_state || {}, native=snapshot.nativeTakeProfit || {};
  if (edit.nativeTp) {
    const order=(item.orders || []).find(order=>String(order.id)===String(proof.orderId));
    if (proof.status==='OPEN' && Number(proof.revision)===edit.targetRevision
        && snapshot.ordersReconciled===true && Number(snapshot.ordersObservedAt)>Number(edit.baselineOrdersObservedAt || 0)
        && native.status==='OPEN' && native.exchangeOrderId
        && (snapshot.nativeOpenOrderIds || []).map(String).includes(String(native.exchangeOrderId))
        && order?.kind==='TP' && order.status==='OPEN' && !order.cancel_sent
        && String(order.exchange_order_id)===String(native.exchangeOrderId)
        && same(order.executed_quantity || '0','0') && positive(native.quantity)
        && same(proof.price,native.price) && same(order.price,native.price)
        && same(proof.quantity,native.quantity) && same(order.quantity,native.quantity)) {
      return {phase:'DONE',severity:'success',text:prefix+`TP has been successfully changed. The exchange confirmed the order at the price ${String(native.price)} USDT.`};
    }
    if (Number(proof.revision)===edit.targetRevision && proof.status==='BLOCKED') return {phase:'BLOCKED',severity:'error',text:prefix+`TP not confirmed. ${proof.message || 'The exchange did not confirm the placement of the order. Check your protection.'}`};
    if (['STOPPED','RESTARTING'].includes(run.status)) return {phase:'CLOSED',severity:'warning',text:prefix+'position or cycle ended during TP reconciliation. Check the summary in the report.'};
    return waiting(prefix+'the change is saved. We are checking the new TP with the exchange - the placement has not yet been confirmed.');
  }
  const software=snapshot.exitProtection;
  if (software && Number(software.revision)===edit.targetRevision && ['ARMED','FLAT'].includes(software.status)
      || edit.requestedTp == null && edit.requestedSl == null && run.take_profit_pct == null && run.stop_loss_pct == null) {
    return {phase:'DONE',severity:'success',text:prefix+'TP/SL settings have been applied successfully.'};
  }
  return waiting(prefix+'TP/SL settings saved. Awaiting confirmation that they have taken effect.');
}
