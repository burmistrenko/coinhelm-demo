import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { Box, Button, Stack, TextField, Typography } from '@mui/material';
import {nativeTpInitialInput,nativeTpQuoteInput,nativeTpPercent} from '../retainedNativeTpInput';
const money=value=>value==null?'—':`${Number(value).toLocaleString('en-US',{maximumFractionDigits:8})} USDT`;
const pending=result=>['SUBMITTING','ACCEPTED','UNCERTAIN'].includes(result?.status);
export default function RetainedNativeTp({api,run,onDone}) {
  const [input,setInput]=useState(()=>nativeTpInitialInput(run)),[result,setResult]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const active=useRef(true);
  useEffect(()=>{active.current=true;return()=>{active.current=false;};},[]);
  const call=async action=>{
    if(busy)return;
    const prior=result;
    setBusy(true);setError('');
    if(action==='apply')setResult({...prior,status:'SUBMITTING'});
    try {
      const fresh=await api.retainedNativeTp(action,{runId:run.id,...(action==='quote'?nativeTpQuoteInput(input):{}),editId:action==='quote'?undefined:prior?.editId});
      if(!active.current)return;
      if(action==='status' && fresh.status==='QUOTED'){setResult(null);setError('The change was not sent. Repeat the calculation using fresh data.');return;}
      setResult(fresh);
      if(action==='quote')setInput(old=>({...old,price:fresh.price,percent:old.mode==='percent'?old.percent:nativeTpPercent(fresh.price,fresh.averagePrice,fresh.signedQuantity)}));
      if(fresh.status==='DONE')onDone?.();
    } catch(failure){if(active.current)setError(failure.message);}
    finally{if(active.current)setBusy(false);}
  };
  useEffect(()=>{
    if(!pending(result)||busy)return undefined;
    const timer=setTimeout(()=>call('status'),3000);
    return()=>clearTimeout(timer);
  },[result,busy]);
  const native=run.snapshot?.nativeTakeProfit;
  const notice = error ? { severity: 'error', text: error }
    : result?.status === 'REJECTED' ? { severity: 'error', text: result.message || 'The change has not been confirmed. Check the current protection status and calculate again.' }
    : pending(result) ? { severity: 'info', text: 'Reconciling the exact order with the exchange. Resubmission is blocked. While its outcome is unknown, the competing software TP is paused; the exchange order is not yet confirmed.' }
    : result?.status === 'DONE' ? { severity: 'success', text: 'The exchange confirmed the TP price. Software TP market closing is disabled.' }
    : run.retained_tp_mode === 'NATIVE_ERROR' ? { severity: 'error', text: 'The exchange TP was canceled or rejected. There is no automatic retry or market exit for TP. Check protection.' }
    : run.retained_tp_mode === 'PENDING' && !result ? { severity: 'warning', text: 'The previous TP submission needs reconciliation. Wait for the status update; resubmission is blocked.' }
    : null;
  return <Stack spacing={1.5} sx={{p:2,border:'1px solid',borderColor:'divider',borderRadius:2}}>
    <EventNotice active={Boolean(notice)} severity={notice?.severity} noticeKey={`retained-tp:${run.id}`}>{notice?.text}</EventNotice>
    <Typography fontWeight={700}>Exchange TP · Limit PostOnly · reduce-only</Typography>
    <Typography variant="body2">Closing order for the entire remainder of the position. Once confirmed by the exchange, it works without CoinHelm. Execution - according to the maker fee rate; PostOnly may be rejected when crossing the market.</Typography>
    {native?<Typography>TP order: {money(native.price)} · remainder {native.quantity} · {native.status}</Typography>:null}
    <Typography variant="body2">Average entry price: {money(run.snapshot?.position?.avgPrice)} · Mark: {money(run.snapshot?.markPrice)}.</Typography>
    <TextField size="small" label="Take Profit, % from the average entry price" value={input.percent}
      disabled={busy||pending(result)||(run.retained_tp_mode==='PENDING'&&!result)}
      slotProps={{htmlInput:{inputMode:'decimal'}}}
      helperText="The percentage of price movement without multiplying by leverage. The exact price and total after fees are in the calculation below."
      onChange={event=>{setInput(old=>({...old,percent:event.target.value,mode:'percent'}));setResult(null);setError('');}} />
    <TextField size="small" label="Exchange TP price, USDT" value={input.mode==='percent'&&!result?'':input.price} disabled={busy||pending(result)||(run.retained_tp_mode==='PENDING'&&!result)}
      helperText={input.mode==='percent'?'Calculate TP to round its price to the exchange tick size. You can enter a price directly instead of a percentage.':'Change the percentage above or enter a price directly.'}
      onChange={event=>{const price=event.target.value;setInput({price,percent:nativeTpPercent(price.replace(',','.'),run.snapshot?.position?.avgPrice,run.snapshot?.signedQuantity),mode:'price'});setResult(null);setError('');}} />
    {['QUOTED','DONE'].includes(result?.status)?<Box sx={{p:2,border:'1px solid',borderColor:'divider',borderRadius:2}}>
      <Typography fontWeight={700}>Calculation of exchange TP</Typography>
      {Number(result.requestedPrice)!==Number(result.price)?<Typography>Adjusted level {money(result.requestedPrice)} → {money(result.price)} rounded to the exchange tick size {money(result.tick)}.</Typography>:null}
      <Typography>Actual TP after rounding: {Number(result.effectiveTakeProfitPct).toLocaleString('en-US',{maximumFractionDigits:8})}% from the average entry price.</Typography>
      <Typography>{result.side==='Sell'?'SELL':'BUY'} {result.quantity} · price {money(result.price)}.</Typography>
      <Typography>Position PnL before the exit fee: {money(result.grossUsdt)} · maker exit fee: {money(result.exitFeeUsdt)}.</Typography>
      <Typography>Calculation scope: the entire current position · {result.quantity} {run.symbol.replace(/USDT$/, '')}.</Typography>
      <Typography fontWeight={700}>Estimation of the NET cycle after closing the current position: {money(result.totalNetUsdt)}.</Typography>
      <Typography variant="caption">Includes paid fees and accrued funding. Future funding and position changes are not included. Software TP is replaced by exchange TP only after exact confirmation. SL is not changed by this action.</Typography>
    </Box>:null}
    <Box>{result?.status==='QUOTED'?<Button variant="contained" disabled={busy} onClick={()=>call('apply')}>{result.existingOrderId?'Confirm change in exchange TP':'Confirm placement of TP on the exchange'}</Button>
      :<Button variant="outlined" disabled={busy||pending(result)||(run.retained_tp_mode==='PENDING'&&!result)} onClick={()=>call('quote')}>{busy?'Reconciling…':'Calculate exchange TP'}</Button>}</Box>
  </Stack>;
}
