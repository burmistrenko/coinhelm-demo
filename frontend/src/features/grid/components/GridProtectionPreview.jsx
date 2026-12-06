import { protectionPrice } from '../../calculator/calculatorProtectionPercent';
import { unchangedNativeTpPrice, separateNativeTpEditor } from '../gridProtectionDraft';
import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useState } from 'react';
import { Box, Button, Stack, Typography } from '@mui/material';
import { gridProtectionLevel, gridProtectionEstimate, gridProtectionScope } from '../gridProtectionPreview';
const money=value=>value==null?'—':`${Number(value).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:3})} USDT`;
const price=value=>value==null?'Off':`${Number(value).toLocaleString('en-US',{maximumFractionDigits:12})} USDT`;
export default function GridProtectionPreview({ api, run, values, orders=[] }) {
  const [evidence,setEvidence]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [revision,setRevision]=useState(0);
  useEffect(()=>{
    let active=true;
    setBusy(true);setEvidence(null);setError('');
    api.quoteNeutralGridClose(run.id).then(result=>{
      if(!active)return;
      if(result.status!=='READY'||result.runId!==run.id)throw Error(result.message||'History and fees not verified.');
      setEvidence(result);
    }).catch(failure=>{if(active)setError(failure.message);}).finally(()=>{if(active)setBusy(false);});
    return()=>{active=false;};
  },[api,run.id,revision]);
  const short=run.plan.gridType==='SHORT';
  const cycleTp=run.cycle_native_tp_enabled && !separateNativeTpEditor(run);
  const nativeTp=run.cycle_native_tp_enabled || separateNativeTpEditor(run);
  const shortEntry=orders.find(order=>order.kind==='ENTRY')?.avg_price;
  const reference=short?shortEntry:evidence?.averagePrice;
  const match=evidence && Number(evidence.signedQuantity)===Number(run.snapshot?.signedQuantity)
    && Number(evidence.averagePrice)===Number(run.snapshot?.position?.avgPrice);
  const changes=match ? '' : evidence ? 'The position changed after the calculation. Update your data.' : '';
  return <Stack spacing={1.5}>
    <Typography fontWeight={700}>{nativeTp&&!cycleTp?'Estimated result if SL triggers':'Estimated result if TP / SL triggers'}</Typography>
    <Typography variant="body2">Average position price: {price(evidence?.averagePrice ?? run.snapshot?.position?.avgPrice)}{short?`${nativeTp&&!cycleTp ? '' : ` · TP basis: ${values.positionTpMode ? `average price of position ${price(values.expectedAveragePrice)}` : run.plan.takeProfitReference === 'LAST_BUY' ? `last BUY ${price(run.plan.takeProfitReferencePrice)}` : `first SELL ${price(shortEntry)}`}`} · SL basis: first SELL ${price(shortEntry)}`:''}</Typography>
    <Box sx={{display:'grid',gap:2,gridTemplateColumns:{xs:'1fr',sm:'1fr 1fr'}}}>
      {(nativeTp&&!cycleTp?['stopLossPct']:['takeProfitPct','stopLossPct']).map(field=>{
        let level=null,problem='';
        try {level=field==='takeProfitPct' && unchangedNativeTpPrice(values) ? unchangedNativeTpPrice(values) : field === 'takeProfitPct' && values.positionTpMode ? protectionPrice({direction:Number(values.expectedSignedQuantity)>0?'LONG':'SHORT',averagePrice:values.expectedAveragePrice,tickSize:run.plan.priceTick},'takeProfit',values.takeProfitPct) : gridProtectionLevel(run,field,values[field],reference);} catch(failure){problem=failure.message;}
        const maker=cycleTp&&field==='takeProfitPct';
        const scope=maker
          ? (run.snapshot?.ordersReconciled === true && run.snapshot?.nativeTakeProfit ? gridProtectionScope(evidence?.signedQuantity, run.snapshot.nativeTakeProfit) : null)
          : gridProtectionScope(evidence?.signedQuantity);
        const nativeQuantity=maker?scope?.quantity:null;
        const passive=maker&&level!=null&&evidence ? (Number(evidence.signedQuantity)<0 ? evidence.bestBid : evidence.bestAsk) : null;
        const actual=passive!=null ? (Number(evidence.signedQuantity)<0 ? Math.min(Number(level),Number(passive)) : Math.max(Number(level),Number(passive))) : level;
        const result=match&&scope&&(!maker||nativeQuantity!=null)?gridProtectionEstimate(evidence,actual,maker?nativeQuantity:null):null;
        return <Box key={field} sx={{p:2,border:'1px solid',borderColor:'divider',borderRadius:2}}>
          <Typography fontWeight={700}>{field==='takeProfitPct'?'Take Profit':'Stop Loss'} · {problem?'Not calculated':price(level)}</Typography>
          {problem?<Typography variant="caption">{problem}</Typography>:null}
          {maker&&level!=null?<Typography variant="body2">Exchange PostOnly TP for the remaining quantity · {nativeQuantity ?? 'volume to be confirmed'}.</Typography>:null}
          {maker&&actual!=null&&Number(actual)!==Number(level)?<EventNotice severity="warning" noticeKey={`protection-preview:${run.id}`}>The level is already crossing the market. PostOnly will be placed at a more favorable passive price {price(actual)}; calculation below - at this price. There is no market exit via TP.</EventNotice>:null}
          {level!=null&&result?<>
            <Typography variant="body2">Quantity included in the calculation: {scope.quantity.toLocaleString('en-US')} of {scope.positionQuantity.toLocaleString('en-US')} {run.symbol.replace(/USDT$/, '')}.</Typography>
            <Typography variant="body2">{scope.partial ? `${scope.remainingQuantity.toLocaleString('en-US')} ${run.symbol.replace(/USDT$/, '')} will remain after this TP. The result for that remaining quantity is excluded.` : 'The calculation covers the entire current position.'}</Typography>
            <Typography variant="body2">{scope.partial ? 'This TP is before the exit fee' : 'Position before exit fee'}: {money(result.gross)}</Typography>
            <Typography variant="body2">Exit {maker ? 'PostOnly · maker' : 'Market · taker'}: {money(result.exitFee)}</Typography>
            <Typography variant="body2">{scope.partial ? 'This TP is after exit fee' : 'Position after exit fee'}: {money(result.positionAfterExitFee)}</Typography>
            <Typography fontWeight={700} color={scope.partial ? 'text.primary' : result.total>=0?'success.main':'error.main'}>{scope.partial ? 'Estimate: realized NET + this TP, excluding the remaining position' : 'Estimated cycle NET after closing the current position'}: {money(result.total)}</Typography>
          </>:level!=null?<Typography variant="body2">The result after fees is not confirmed.</Typography>:null}
        </Box>;
      })}
    </Box>
    {evidence&&match?<Typography variant="caption" color="text.secondary">Included for the current cycle: realized result before fees {money(evidence.realizedGrossUsdt)}, fees paid {money(evidence.paidFeesUsdt)}, accrued funding {money(evidence.fundingUsdt)}. They are included in the total once. Volume: {Number(evidence.quantity).toLocaleString('en-US')}. Reconciliation: {new Date(Number(evidence.observedAtMs)).toLocaleString('en-US')}.</Typography>:null}
    {error||changes?<EventNotice severity="info" noticeKey={`protection-preview:${run.id}`}>{error||changes}</EventNotice>:null}
    <Typography variant="caption" color="text.secondary">{nativeTp&&!cycleTp ? 'The TP calculation is shown in the exchange order editor above. ' : 'PostOnly TP is calculated for the currently confirmed quantity reserved for TP only. The rest of the position is excluded from this estimate. '}SL is calculated for the full quantity using the taker fee rate. Actual fills, future fees and funding can change the result. Grid orders can change the position before SL triggers.</Typography>
    <Box><Button size="small" disabled={busy} onClick={()=>setRevision(value=>value+1)}>{busy?'Reconciling fees…':'Update calculation'}</Button></Box>
  </Stack>;
}
