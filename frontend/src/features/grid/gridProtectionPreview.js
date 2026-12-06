import { gridTpEdge, gridTpEdgePolicy } from './gridTpPolicy.js';
const finite = value => value != null && String(value).trim() !== '' && Number.isFinite(Number(value));
const fraction = value => {
  const [whole, tail = ''] = String(value).split('.');
  if (!/^\d+$/.test(whole) || (tail && !/^\d+$/.test(tail))) throw Error('Incorrect percentage or price.');
  return [BigInt(whole + tail),10n ** BigInt(tail.length)];
};
export function gridProtectionLevel(run, field, percent, reference) {
  if (typeof percent === 'string') percent = percent.trim().replace(',', '.');
  const short = run.plan.gridType === 'SHORT';
  if(gridTpEdgePolicy(run.plan) && field==='takeProfitPct')reference=gridTpEdge(run);
  else if(short && field==='takeProfitPct' && run.plan.takeProfitReference==='LAST_BUY')reference=run.plan.takeProfitReferencePrice;
  if (percent == null || String(percent).trim() === '') {
    if (field === 'takeProfitPct' && gridTpEdgePolicy(run.plan)) percent = '0.5';
    else return short && field === 'takeProfitPct' && finite(run.plan.automaticTakeProfitPrice) ? String(run.plan.automaticTakeProfitPrice) : null;
  }
  if (!finite(reference) || Number(reference)<=0 || !finite(percent) || Number(percent)<=0 || Number(percent)>=100) throw Error('You need a confirmed entry price and a percentage from 0 to 100.');
  const side = short ? -1 : Number(run.snapshot.signedQuantity)>0 ? 1 : -1;
  const direction = field === 'takeProfitPct' ? side : -side;
  if (!short && !(field === "takeProfitPct" && gridTpEdgePolicy(run.plan))) return Number(reference)*(1+direction*Number(percent)/100);
  const [a,ad]=fraction(reference),[p,pd]=fraction(percent),[t,td]=fraction(run.plan.priceTick);
  if (t<=0n) throw Error('The exchange has not confirmed the tick size.');
  const n=a*(100n*pd+BigInt(direction)*p)*td, d=ad*100n*pd*t;
  const ticks=(field==='stopLossPct' && short) || (field==='takeProfitPct' && direction>0) ? (n+d-1n)/d : n/d;
  const digits=td.toString().length-1,raw=(ticks*t).toString().padStart(digits+1,'0');
  return digits ? `${raw.slice(0,-digits)}.${raw.slice(-digits)}` : raw;
}
export function gridProtectionEstimate(evidence, level, nativeQuantity = null) {
  if (![level,evidence?.signedQuantity,evidence?.averagePrice,nativeQuantity == null ? evidence?.takerFeeRate : evidence?.makerFeeRate,evidence?.gridProfitUsdt].every(finite)) return null;
  const inventory=Number(evidence.signedQuantity);
  const signed=nativeQuantity == null ? inventory : Math.sign(inventory)*Number(nativeQuantity);
  if (nativeQuantity != null && (!finite(nativeQuantity)||Number(nativeQuantity)<=0||Math.abs(signed)>Math.abs(inventory))) return null;
  const price=Number(level),average=Number(evidence.averagePrice),taker=Number(nativeQuantity == null ? evidence.takerFeeRate : evidence.makerFeeRate);
  if (!signed || price<=0 || average<=0 || taker<0 || taker>=1) return null;
  const gross=signed*(price-average),exitFee=Math.abs(signed)*price*taker;
  return {gross,exitFee,positionAfterExitFee:gross-exitFee,total:Number(evidence.gridProfitUsdt)+gross-exitFee};
}

export function gridProtectionScope(signedQuantity, nativeTakeProfit = null) {
  if (!finite(signedQuantity) || Number(signedQuantity) === 0) return null;
  const positionQuantity = Math.abs(Number(signedQuantity));
  const quantity = nativeTakeProfit == null ? positionQuantity : Number(nativeTakeProfit.quantity);
  if (nativeTakeProfit != null && (nativeTakeProfit.status !== 'OPEN' || !finite(nativeTakeProfit.quantity))) return null;
  if (!(quantity > 0) || quantity > positionQuantity) return null;
  return {quantity, positionQuantity, remainingQuantity: positionQuantity - quantity, partial: quantity < positionQuantity};
}
