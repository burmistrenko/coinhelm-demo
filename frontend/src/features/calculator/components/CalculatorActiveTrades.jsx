import ConfirmationDialog from '../../../components/ConfirmationDialog';
import { calculatorReplacementState } from '../calculatorEntryManagement';
import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Card, CardContent, Stack, Typography } from '@mui/material';
import { useAccount } from '../../../app/AccountContext';

const statuses = {
  ACTIVE: 'Position is active', ENTRY_OPEN: 'Awaiting entry fill',
  SUBMITTED: 'Entry submitted', SUBMITTING: 'Submission is being checked',
  CLOSING_MANUAL: 'Position is closing', NEEDS_ATTENTION: 'Reconciliation required',
};
const number = (value) => value == null ? '—' : Number(value).toLocaleString('en-US', { maximumFractionDigits: 8 });

export default function CalculatorActiveTrades({ selectedSymbol, onSelect, onPrepare, onChanged }) {
  const { api, accountId, account } = useAccount();
  const [snapshot, setSnapshot] = useState(null);
  const [error, setError] = useState('');
  const [candidate,setCandidate]=useState(null),[operation,setOperation]=useState(null),[notice,setNotice]=useState(''),[revision,setRevision]=useState(0);
  const currentAccount=useRef(accountId);currentAccount.current=accountId;const scopeVersion=useRef(0);
  useEffect(()=>{scopeVersion.current+=1;setCandidate(null);setOperation(null);setNotice('');},[accountId]);
  const cancel=async()=>{
    const selected=candidate;if(!selected||operation)return;setCandidate(null);setError('');setNotice('Canceling only the unfilled remainder of the entry order. No new order is being submitted.');setOperation({...selected,commandId:null});
    const owner=accountId,version=scopeVersion.current;
    try{const result=await api.cancelDashboardOrder({accountId:owner,symbol:selected.row.symbol,orderId:selected.row.exchangeOrderId});
      if(currentAccount.current===owner&&scopeVersion.current===version)setOperation({...selected,commandId:result.commandId});
    }catch(e){if(currentAccount.current===owner&&scopeVersion.current===version){setError(e.message);setNotice('The result of the cancellation has not been confirmed. A new entry is not created; check the order status.');setOperation(null);}}
  };
  useEffect(()=>{
    if(!operation?.commandId)return;let active=true,timer;
    const poll=async()=>{try{
      const command=await api.getDashboardOrderCancellation(operation.commandId);if(!active)return;
      if(command.status==='ERROR'){setError(command.error||'Cancellation not confirmed.');setNotice('Cancellation not confirmed. A new entry is not created.');setOperation(null);return;}
      if(command.status==='DONE'){
        const result=await api.getCalculatorSnapshot(operation.row.symbol);if(!active)return;
        const state=calculatorReplacementState(operation.row.orderId,result.context?.submission);
        if(state==='CANCELLED'){
          setOperation(null);setRevision(v=>v+1);onChanged?.();
          if(operation.replace){onPrepare?.(operation.row);setNotice('Entry cancellation confirmed. The original plan has been copied into the form. Edit the price, calculate again and confirm the new entry.');}
          else setNotice('Entry cancellation confirmed by the exchange.');
          return;
        }
        if(state==='FILLED'||state==='BLOCKED'){setOperation(null);setRevision(v=>v+1);onChanged?.();setNotice('The entry filled or needs reconciliation. No new order was created. Refresh the data before managing the actual position.');return;}
        setNotice('The cancellation command has been processed. Awaiting a confirmed final status for the entry order from the exchange; no new order is being submitted.');
      }
    }catch(e){if(active)setError(e.message);}
      if(active)timer=setTimeout(poll,2000);};
    poll();return()=>{active=false;clearTimeout(timer);};
  },[operation?.commandId,api,accountId]);
  useEffect(() => {
    let active = true, timer;
    async function load() {
      try {
        const result = await api.getCalculatorActiveOrders();
        if (active) {
          if (result.accountId !== accountId) throw new Error('The account has changed. Refreshing the trade list.');
          setSnapshot(result); setError('');
        }
      } catch (e) { if (active) setError(e.message); }
      finally { if (active) timer = window.setTimeout(load, 10_000); }
    }
    setSnapshot(null); setError(''); load();
    return () => { active = false; window.clearTimeout(timer); };
  }, [accountId, api, revision]);
  const rows = snapshot?.accountId === accountId ? snapshot.items : null;
  return <Stack spacing={1.5}>
    <Typography variant="h6" fontWeight={900}>Calculator trades{rows ? ` · ${rows.length}` : ''}</Typography>
    {notice ? <Alert severity={operation?'warning':'info'}>{notice}</Alert> : null}
    {error ? <Alert severity="warning">Trade management: {error}.{rows ? ' The latest received data is shown.' : ''}</Alert> : null}
    {!rows && !error ? <Typography color="text.secondary">Loading active trades…</Typography> : null}
    {rows?.length === 0 ? <Typography color="text.secondary">There are no active trades on the selected account.</Typography> : null}
    {rows?.map((row) => <Card key={row.orderId} variant="outlined"><CardContent>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'center' }}>
        <Stack flexGrow={1} spacing={.5}>
          <Typography fontWeight={900}>{row.symbol} · {row.direction}</Typography>
          <Typography variant="body2">{statuses[row.status] || row.status}</Typography>
          {row.status==='ENTRY_OPEN'&&<Typography variant="body2">Saved plan: entry {number(row.entryPrice)} USDT · quantity {number(row.plannedQuantity)} · order {row.exchangeOrderId||'unconfirmed'}</Typography>}
          {Number(row.filledQuantity) > 0 ? <Typography variant="body2">Filled quantity: {number(row.filledQuantity)} · average price: {number(row.averagePrice)} USDT</Typography> : null}
          {row.error ? <Typography variant="body2" color="warning.main">{row.error}</Typography> : null}
          <Typography variant="caption" color="text.secondary">Last reconciliation: {new Date(row.updatedAt).toLocaleTimeString('en-US')}</Typography>
        </Stack>
        {row.status==='ENTRY_OPEN'&&row.exchangeOrderId&&<Stack direction={{xs:'column',sm:'row'}} spacing={1}>
          <Button variant="contained" disabled={Boolean(operation)||Boolean(error)||!row.inputs?.entryPrice} onClick={()=>setCandidate({row,replace:true})}>Edit entry</Button>
          <Button variant="outlined" color="error" disabled={Boolean(operation)||Boolean(error)} onClick={()=>setCandidate({row,replace:false})}>Cancel entry</Button>
        </Stack>}
        <Button variant="outlined" disabled={row.symbol === selectedSymbol} onClick={() => onSelect(row.symbol)}>
          {row.symbol === selectedSymbol ? 'Selected' : 'Manage'}
        </Button>
      </Stack>
    </CardContent></Card>)}
    <ConfirmationDialog open={Boolean(candidate)} title={candidate?.replace?'Edit pending entry':'Cancel pending entry'}
      description={candidate?.replace?'First, cancel the existing order. After the exchange confirms cancellation, the original plan is copied into the form. A new order requires a separate calculation and confirmation.':'Only the unfilled remainder of the selected entry will be canceled. Any filled quantity remains in the position.'}
      details={candidate?[`Account: ${account?.title || 'selected'} · ${account?.exchange || ''} · ${account?.tradingMode || ''}.`,`${candidate.row.symbol} · ${candidate.row.direction} · order ${candidate.row.exchangeOrderId}.`,'If the entry fills during cancellation, no new entry is created automatically.']:[]}
      confirmLabel={candidate?.replace?'Cancel and change plan':'Confirm entry cancellation'} confirmColor="warning" onCancel={()=>setCandidate(null)} onConfirm={cancel}/>
  </Stack>;
}
