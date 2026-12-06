import { gridTpEdge, gridTpEdgePolicy } from './gridTpPolicy.js';
import { nativeTpPercent } from './retainedNativeTpInput.js';
const percent = value => String(value ?? '').trim().replace(',', '.');
export const sameProtectionPercent = (a, b) => Number(percent(a)) === Number(percent(b));
export const separateNativeTpEditor = run => run?.status === 'POSITION_ONLY' || Boolean(run?.retained_tp_mode && run.retained_tp_mode !== 'SOFTWARE');

export function currentGridProtectionDraft(run, orders = []) {
  const snapshot = run.snapshot || {};
  const native = snapshot.nativeTakeProfit;
  const usesNative = Boolean(run.cycle_native_tp_enabled || (run.retained_tp_mode && run.retained_tp_mode !== 'SOFTWARE'));
  const short = run.plan?.gridType === 'SHORT';
  const reference = gridTpEdge(run) ?? snapshot.position?.avgPrice;
  const positionTpMode = Boolean(run.cycle_native_tp_enabled && !separateNativeTpEditor(run));
  const nativePrice = usesNative && snapshot.ordersReconciled === true && native?.status === 'OPEN' && Number(native.price) > 0 ? String(native.price) : null;
  const takeProfitPct = usesNative
    ? nativePrice ? nativeTpPercent(nativePrice, reference, short ? '-1' : snapshot.signedQuantity) : ''
    : String(run.take_profit_pct ?? '');
  return { revision: run.protection_revision, takeProfitPct, stopLossPct: String(run.stop_loss_pct ?? ''),
    edgeTpMode: gridTpEdgePolicy(run.plan), positionTpMode, expectedAveragePrice: snapshot.position?.avgPrice, expectedSignedQuantity: snapshot.signedQuantity,
    initialTakeProfitPct: takeProfitPct, initialStopLossPct: String(run.stop_loss_pct ?? ''),
    savedTakeProfitPct: run.take_profit_pct ?? null, sourceNativePrice: nativePrice,
    nativePercentUnknown: usesNative && !takeProfitPct };
}

// Displayed inverse percentages are rounded. Never send them back as a changed
// TP merely because the user changed SL, or re-price a native order by one tick.
export function gridProtectionPolicyValues(draft) {
  return { ...draft, takeProfitPct: (draft.positionTpMode || sameProtectionPercent(draft.takeProfitPct, draft.initialTakeProfitPct))
    ? draft.savedTakeProfitPct : draft.takeProfitPct };
}
export function gridProtectionDraftChanged(draft) {
  return Boolean(draft && (!sameProtectionPercent(draft.takeProfitPct, draft.initialTakeProfitPct)
    || !sameProtectionPercent(draft.stopLossPct, draft.initialStopLossPct)
    || (draft.stopLossEnabled === false && Number(percent(draft.initialStopLossPct)) !== 0)));
}
export function unchangedNativeTpPrice(draft) {
  return draft.sourceNativePrice && sameProtectionPercent(draft.takeProfitPct, draft.initialTakeProfitPct)
    ? draft.sourceNativePrice : null;
}

export function gridProtectionPositionRequest(draft) {
  return draft.positionTpMode && !sameProtectionPercent(draft.takeProfitPct, draft.initialTakeProfitPct)
    ? {positionTakeProfitPct: draft.edgeTpMode && !percent(draft.takeProfitPct) ? "0.5" : percent(draft.takeProfitPct), expectedAveragePrice: draft.expectedAveragePrice, expectedSignedQuantity: draft.expectedSignedQuantity} : {};
}
export function validPositionTpDraft(draft) {
  return !draft.positionTpMode || sameProtectionPercent(draft.takeProfitPct, draft.initialTakeProfitPct)
    || (draft.edgeTpMode && percent(draft.takeProfitPct) === '')
    || (percent(draft.takeProfitPct) !== '' && Number(percent(draft.takeProfitPct)) > 0 && Number(percent(draft.takeProfitPct)) < 100);
}
