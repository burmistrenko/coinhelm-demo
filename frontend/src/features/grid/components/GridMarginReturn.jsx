import { pendingMarginReturn, validMarginTarget, showMarginEstimate, marginReturnRequests } from '../gridMarginReturnState';
import { gridConfirmationSessions, gridDecimalInput } from '../gridPositionControl';
import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField, Typography } from '@mui/material';
const money = v => Number(v).toLocaleString('en-US',{maximumFractionDigits:4});
// display only: a quote amount is shown only when the source value is a finite number or a non-empty
// numeric string. Missing / null / empty / non-finite / other types show an explicit unconfirmed dash — never a
// fabricated 0 or NaN. A real numeric 0 is valid. No arithmetic, inference or default is applied.
const confirmedAmount = v => (typeof v === 'number' || (typeof v === 'string' && v.trim() !== '')) && Number.isFinite(Number(v));
const UNCONFIRMED = '— not confirmed';
const quoteUsdt = v => confirmedAmount(v) ? `${money(v)} USDT` : UNCONFIRMED;
// `availability` (optional; supplied only by the ordinary LONG Demo PositionControls):
// { reason, epoch } of the parent's latest margin availability. When present, a new quote, a return
// confirmation, a transfer and a target edit are refused while `reason` is set, after the epoch changed
// (also OPEN → FLAT → OPEN), after the scope changed or after unmount — re-checked at call time, not only
// via disabled DOM. In that mode the LATEST `disabled` (new quote/target edit) and `applyDisabled` (return
// confirmation/transfer), an own request in flight and a sent return are re-checked at call time too. An estimate is bound to the epoch it was requested in and stays stale afterwards.
// Status/history reads and the read-only reconciliation of a sent return are NOT affected.
// only with `availability`: the final "Confirm return" confirmation is an explicit session
// (shared gridConfirmationSessions, in-memory UI bookkeeping, never sent). Back / Escape / backdrop, every
// internal close, a scope/quote/target/epoch change and unmount revoke it synchronously; a captured confirm of a
// cancelled or older session sends nothing and never closes a newer one; a fresh "Return" opens a new session.
// A sent return keeps its pending/uncertain read-only reconciliation unchanged.
// `availability` absent (Live, SHORT, Neutral and any other caller): the availability/confirmation-session
// lifecycle above keeps exactly the previous behaviour. This refers ONLY to that lifecycle; the separate
// `decimalInput` flag below is independent and is documented there.
// `decimalInput` (optional; passed true only by Demo callers — ordinary LONG PositionControls and the
// SHORT/Neutral NeutralGridPanel — independently of `availability`): the target is a text field with a decimal
// keyboard; an edit with exactly one comma and no dot is stored with a dot (shared gridDecimalInput), and quote,
// apply and estimate additionally require the shared strict decimal syntax (validMarginTarget {decimalSyntax}).
// Bounds 3..100, default 5, request lifecycle and invalidation are unchanged. The quote/apply targetPct is the
// stored canonical dot text (surrounding spaces trimmed). Default false: legacy number input, parser and payload.
export default function GridMarginReturn({api,symbol,neutralRunId,working=false,disabled,applyDisabled=disabled,onDone,contextKey='',availability=null,decimalInput=false}) {
  const decimalText=Boolean(decimalInput);
  const targetOptions=decimalText?{decimalSyntax:true}:undefined;
  const [target,setTarget]=useState('5');
  const [quote,setQuote]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[confirm,setConfirm]=useState(false);
  const [history,setHistory]=useState(null);
  const requests=useRef(null);
  if(!requests.current)requests.current=marginReturnRequests();
  const scope=useMemo(()=>({}),[api,symbol,neutralRunId,working,contextKey]);
  const guarded=Boolean(availability);
  const lockReason=guarded?String(availability.reason||''):'';
  const lockEpoch=guarded?availability.epoch:undefined;
  // final-confirmation sessions (consulted only when guarded; revoke() is inert otherwise).
  const sessions=useRef(null);if(!sessions.current)sessions.current=gridConfirmationSessions();
  const closeConfirm=()=>{sessions.current.revoke();setConfirm(false);};
  const returnContext=()=>[scope,quote,lockEpoch,target];
  // Latest rendered props/state, read at call time by callbacks captured in older renders.
  const latest=useRef(null);latest.current={availability:availability||null,scope,
    disabled:Boolean(disabled),applyDisabled:Boolean(applyDisabled),busy,quote};
  const inFlight=useRef(0); // guarded only: version of the own quote/apply request, set synchronously
  const mounted=useRef(true);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;sessions.current.revoke();};},[]);
  // Captured by every callback of this render; always false without `availability`.
  const refused=()=>guarded&&(!mounted.current||latest.current.scope!==scope||!latest.current.availability
    ||Boolean(latest.current.availability.reason)||latest.current.availability.epoch!==lockEpoch);
  // before any state change or request, also honour the LATEST disabled/applyDisabled and an
  // own request / sent return still in progress (stale handlers must not bypass the disabled DOM).
  const blocked=()=>guarded&&(refused()||latest.current.busy||inFlight.current!==0||Boolean(latest.current.pending));
  const refusedQuote=()=>guarded&&(blocked()||latest.current.disabled);
  const refusedApply=current=>guarded&&(blocked()||latest.current.applyDisabled||!current||latest.current.quote!==current);
  useEffect(()=>{if(guarded)closeConfirm();},[guarded,lockEpoch,lockReason]);
  useEffect(()=>{if(guarded&&applyDisabled)closeConfirm();},[guarded,applyDisabled]);
  const lockDisabled=disabled||Boolean(lockReason);
  const lockApplyDisabled=applyDisabled||Boolean(lockReason);
  const pending=quote?._scope===scope&&pendingMarginReturn(quote);
  latest.current.pending=pending; // a stale handler must not retire the read-only reconciliation of a sent return
  const estimate=quote?._scope===scope&&showMarginEstimate(quote,target,targetOptions)&&(!guarded||(!lockReason&&quote._epoch===lockEpoch));
  const accept=(value,epoch)=>{
    if(pendingMarginReturn(value)||['QUOTED','ANALYSIS'].includes(value?.status))setQuote({...value,_scope:scope,...(guarded?{_epoch:epoch}:{})});
    else {setQuote(null);if(value)setHistory({...value,_scope:scope});}
  };
  useEffect(()=>{
    const version=requests.current.next();setQuote(null);setHistory(null);closeConfirm();setError('');setBusy(false);inFlight.current=0;
    if(working)return;
    api.gridMarginReturn('status',{symbol,neutralRunId}).then(value=>{
      if(!requests.current.current(version))return;
      // Historical estimates are never restored into the current calculator.
      if(pendingMarginReturn(value))setQuote({...value,_scope:scope});
      else if(value&&value.status!=='QUOTED')setHistory({...value,_scope:scope});
    }).catch(()=>{});
    return()=>{requests.current.next();};
  },[api,symbol,neutralRunId,working,contextKey]);
  useEffect(()=>{
    if(!pending)return;
    let alive=true,timer;const version=requests.current.next();
    const poll=async()=>{try{
      const value=await api.gridMarginReturn('status',{symbol,neutralRunId,returnId:quote.returnId});
      if(alive&&requests.current.current(version)){
        if(value?.status==='QUOTED'){setQuote(null);setError('Margin return was not submitted. Calculate again.');}
        else {accept(value);if(value?.status==='DONE')onDone?.();}
      }
    }catch(e){if(alive&&requests.current.current(version))setError(e.message);}
      if(alive&&requests.current.current(version))timer=setTimeout(poll,2000);};
    timer=setTimeout(poll,2000);return()=>{alive=false;clearTimeout(timer);};
  },[pending,quote?.returnId,api,symbol,neutralRunId,contextKey]);
  const run=async action=>{
    if(!validMarginTarget(target,targetOptions)||(action==='apply'&&!estimate))return;
    // latest availability/scope/disabled/applyDisabled/busy/pending, before any request or reset
    if(action==='apply'?refusedApply(quote):refusedQuote()){if(action==='apply')closeConfirm();return;}
    const version=requests.current.next();const previous=quote;if(guarded)inFlight.current=version;setBusy(true);setError('');
    try{
      const value=await api.gridMarginReturn(action,{symbol,neutralRunId,targetPct:decimalText?String(target).trim():target,returnId:action==='apply'?previous.returnId:undefined});
      if(requests.current.current(version)){
        // a late QUOTE result after the availability/scope changed is ignored. A sent return is
        // always accepted (its pending/uncertain state keeps being reconciled read-only).
        if(action!=='apply'&&refused())return;
        accept(value,lockEpoch);if(value?.status==='DONE')onDone?.();}
    }catch(e){if(requests.current.current(version)){
      if(action!=='apply'&&refused())return;
      setError(e.message);setQuote(action==='apply'?{...previous,status:'UNCERTAIN',message:'Checking the margin return outcome with the exchange. Resubmission is prohibited.'}:null);
    }}finally{if(guarded&&inFlight.current===version)inFlight.current=0;if(requests.current.current(version))setBusy(false);}
  };
  // guarded only: the dialog shows and its callbacks are bound to the current session of the current
  // context. Without `availability`: legacy boolean, Back/onClose/confirm exactly as before.
  const confirmSession=guarded?sessions.current.sync(returnContext()):0;
  const confirmShown=guarded&&Boolean(confirmSession)&&confirm===confirmSession;
  const shownSession=confirmShown?confirmSession:0;
  const releaseShown=()=>setConfirm(value=>value===shownSession?false:value);
  const cancelConfirm=guarded?()=>{sessions.current.cancel(shownSession);releaseShown();}:()=>setConfirm(false);
  const confirmReturn=guarded
    ?()=>{
      // Claimed synchronously (once) before the existing run('apply'), which keeps all its own checks.
      if(!sessions.current.claim(shownSession,returnContext()))return;
      releaseShown();
      if(refusedApply(quote))return;
      run('apply');
    }
    :()=>{if(refusedApply(quote)){setConfirm(false);return;}setConfirm(false);run('apply');};
  const scenario=neutralRunId?'for the retained position':'after position-increasing orders fill';
  // the field error uses the SAME effective validMarginTarget predicate (incl. targetOptions) that
  // gates quote/apply. Bounds 3..100 and default 5 are unchanged. With decimalInput (Demo only) the comma→dot
  // storage, strict decimal syntax and trimmed canonical targetPct are new (see header); without it the legacy
  // parser, request target and payload are unchanged.
  const targetInvalid=!validMarginTarget(target,targetOptions);
  // follow-up (Demo only): text field + decimal keyboard so a pasted "3,5" is not emptied by the browser.
  // Live/default: the legacy number input with its native min/max, unchanged.
  const targetInputProps=decimalText?{slotProps:{htmlInput:{inputMode:'decimal'}}}:{type:'number',inputProps:{min:3,max:100}};
  return <Box sx={{mt:3}}><Typography fontWeight={800}>{working ? 'Position reversal and margin return risk' : 'Return margin to the exchange balance'}</Typography>
    <Typography variant="body2" sx={{my:1}}>{working
      ? 'The calculation checks the distance to liquidation across open BUY and SELL orders, including position reduction and reversal. Before returning funds, cancel cell orders using “Keep position only”, then calculate the margin return again.'
      : `Choose a distance to liquidation of at least 3% ${scenario}. The calculation includes reserved fees and uses current exchange data. Funding, new orders and price movement can change this distance.`}</Typography>
    <Stack direction={{xs:'column',md:'row'}} spacing={1.5} alignItems="flex-start" sx={{mt:2}}>
    <TextField fullWidth size="small" {...targetInputProps} label="Distance to liquidation, %" error={targetInvalid} helperText={targetInvalid ? 'Enter a buffer from 3% to 100% inclusive — calculation is unavailable.' : 'From 3% to 100%. Default 5% — above the auto-margin threshold'} value={target} disabled={lockDisabled||busy||pending} onChange={e=>{if(refusedQuote())return;requests.current.next();setTarget(decimalText?gridDecimalInput(e.target.value):e.target.value);setQuote(null);closeConfirm();setError('');}} sx={{width:{xs:'100%',md:280},flexShrink:0}} />
    <Button variant="outlined" sx={{height:40,width:{xs:'100%',md:220},flexShrink:0}} disabled={lockDisabled||busy||pending||targetInvalid} onClick={()=>run('quote')}>{busy ? 'Calculating…' : working ? 'Calculate risk' : 'Calculate margin return'}</Button>
    </Stack>
    {error&&<EventNotice severity="error" sx={{mt:1}}>{error}</EventNotice>}
    {history?._scope===scope&&<Alert severity={history.status==='DONE'?'info':'warning'} sx={{mt:2}}>Past operation: {history.status==='DONE'?`returned ${money(history.amountUsdt)} USDT`:history.message||history.status}{history.updatedAt ? ` · ${new Date(history.updatedAt).toLocaleString('en-US')}` : ''}. This is history, not the amount currently available.</Alert>}
    {pending&&<Alert severity="warning" sx={{mt:2}}>{quote.message||'The margin return is not yet confirmed. Reconciling the result with the exchange; no resubmission is being made.'}</Alert>}
    {estimate&&<Typography variant="caption" display="block" sx={{mt:2}}>Calculation snapshot: {quote.quotedAtMs?new Date(quote.quotedAtMs).toLocaleString('en-US'):quote.createdAt?new Date(quote.createdAt).toLocaleString('en-US'):'time not confirmed'}. This is an estimate; Before return, exchange data is checked again.</Typography>}
    {estimate&&quote?.analysisOnly ? <Stack spacing={1} sx={{mt:2,minWidth:0,overflowWrap:'anywhere'}}>
      <Typography>Estimated margin return limit accounting for open orders <strong>{money(quote.modeledReturnUsdt)} USDT</strong></Typography>
      <Typography variant="caption" color="text.secondary">Mark Price test range {money(quote.reversalAnalysis.lowerMark)}–{money(quote.reversalAnalysis.upperMark)}. For the reversal, the base margin of the new position is taken into account.</Typography>
      <Typography color={Number(quote.collateralDeficitUsdt)>0 ? 'warning.main' : 'text.secondary'}>Current position collateral {money(quote.collateralBefore)} USDT · estimated reserve for position and orders {money(quote.requiredCollateralUsdt)} USDT.</Typography>
      <Typography>Current side {quote.positionSide} buffer {money(quote.projectedDistancePct)}% at Mark {money(quote.adverseMark)} in the scenario where position-increasing orders fill.</Typography>
      {quote.reversalAnalysis.scenarios.map(item => <Typography key={item.kind} color={item.meetsTarget ? 'text.primary' : 'warning.main'}>
        {item.kind==='REVERSAL' ? 'Position reversal' : 'After reduction'} · {item.side} to {money(item.maximumQuantity)} · liquidation ≈ {money(item.liquidationPrice)} buffer ≈ {money(item.distancePct)}% at Mark {money(item.adverseMark)}.
      </Typography>)}
      <Typography color={quote.reversalAnalysis.cashConfirmed ? 'text.secondary' : 'warning.main'}>Reserve of available funds {money(quote.reversalAnalysis.requiredFreeUsdt)} USDT · confirmed after reserves {quote.reversalAnalysis.availableFreeUsdt == null ? '—' : `${money(quote.reversalAnalysis.availableFreeUsdt)} USDT`}.</Typography>
      {!quote.reversalAnalysis.cashConfirmed && <Alert severity="warning">There are no confirmed funds available for this scenario.</Alert>}
    </Stack> : estimate && <Stack spacing={1} sx={{mt:2,minWidth:0,overflowWrap:'anywhere'}}>
      <Typography>Estimated margin return: <strong>{money(quote.amountUsdt)} USDT</strong></Typography>
      {/* the confirmed quote's own calculated collateral BEFORE the return (Bybit: model-inferred, not a
          wallet balance) and its aggregate reserve for the position and increase orders INCLUDING fees (not a
          fee-only amount, not spendable cash). Shown as delivered by the quote; no new arithmetic. */}
      <Typography data-quote-field="collateralBefore">Calculated position collateral before the return: {quoteUsdt(quote.collateralBefore)}</Typography>
      <Typography data-quote-field="reserveUsdt">Calculated reserve for the position and increase orders, including fees: {quoteUsdt(quote.reserveUsdt)}</Typography>
      <Typography>Estimated collateral after margin return: {money(quote.collateralAfter)} USDT. {quote.positionSide || 'LONG'} · position-increasing orders {quote.entryOrderCount ?? quote.buyCount} · volume {money(quote.projectedQuantity)} · liquidation ≈ {money(quote.projectedLiquidation ?? quote.liquidationAfterBuys)} buffer ≈ {money(quote.projectedDistancePct ?? quote.distanceAfterBuysPct)}% at calculated Mark {money(quote.adverseMark ?? quote.lowestMark)} at the time of this snapshot.</Typography>
      {quote.message&&<EventNotice severity={quote.status==='DONE'?'success':'info'}>{quote.message}</EventNotice>}
      {quote.status==='QUOTED'&&<Button color="warning" variant="contained" disabled={lockApplyDisabled||busy||Number(quote.amountUsdt)<=0} onClick={()=>{if(refusedApply(quote))return;setConfirm(guarded?sessions.current.open(returnContext()):true);}}>Return {money(quote.amountUsdt)} USDT</Button>}
    </Stack>}
    <Dialog open={guarded?Boolean(confirmShown&&estimate):confirm&&estimate} onClose={()=>{if(!busy)cancelConfirm();}}><DialogTitle>Return margin · {symbol}?</DialogTitle><DialogContent>
      {quote&&<Typography>Return {money(quote.amountUsdt)} USDT from the position margin to the exchange account balance. Before transferring, we will recheck the selected distance to liquidation {quote.targetPct}% {scenario}.</Typography>}
    </DialogContent><DialogActions><Button onClick={()=>cancelConfirm()}>Back</Button><Button color="warning" disabled={busy||lockApplyDisabled||!estimate} onClick={confirmReturn}>Confirm return</Button></DialogActions></Dialog>
  </Box>;
}
