const decimal=value=>String(value??'').trim().replace(',','.');
export function nativeTpPercent(price,average,signed) {
  if (!(Number(average)>0) || !Number(signed) || !Number.isFinite(Number(price)) || !(Number(price)>0)) return '';
  return String(Number(((Number(price)/Number(average)-1)*100*(Number(signed)>0?1:-1)).toFixed(8)));
}
export function nativeTpInitialInput(run) {
  const native=run.snapshot?.nativeTakeProfit;
  return native?.status === 'OPEN' && run.snapshot?.ordersReconciled === true && native?.price ? {price:String(native.price),percent:nativeTpPercent(native.price,run.snapshot?.position?.avgPrice,run.snapshot?.signedQuantity),mode:'price'}
    : {price:'',percent:'',mode:'default'};
}
export function nativeTpQuoteInput(input) {
  if(input.mode==='percent') {
    const pct=decimal(input.percent);
    if(!/^\d*\.?\d+$/.test(pct)||!(Number(pct)>0&&Number(pct)<100))throw Error('Enter the percentage of TP greater than 0 and less than 100.');
    return {takeProfitPct:pct};
  }
  return {price:decimal(input.price)||undefined};
}
