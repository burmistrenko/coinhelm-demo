import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField, Typography } from '@mui/material';
import ConfirmationDialog from '../../../components/ConfirmationDialog';

const money = value => value == null ? '—' : `${new Intl.NumberFormat('en-US', { maximumFractionDigits: 8 }).format(Number(value))} USDT`;
const unresolved = transfer => ['SUBMITTING','ACCEPTED','UNCERTAIN'].includes(transfer?.status);

export default function CalculatorMarginEditor({ api, position, disabled, onChanged }) {
  const [open, setOpen] = useState(false);
  const [facts, setFacts] = useState(null);
  const [amount, setAmount] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirmation, setConfirmation] = useState(false);
  const requestId = useRef('');
  const sending = useRef(false);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const refresh = async () => {
    setBusy(true); setError('');
    try {
      const fresh = await api.getCalculatorMargin(position.orderId);
      if (active.current) setFacts(fresh);
      if (fresh.transfer?.status === 'CONFIRMED') {
        if (active.current) setAmount('');
        const updated = await api.getCalculatorCloseQuote(position.symbol);
        if (active.current && updated?.orderId === position.orderId) onChanged(updated);
      }
    } catch (failure) { if (active.current) { setFacts(null); setError(failure.message); } }
    finally { if (active.current) setBusy(false); }
  };
  const start = () => {
    requestId.current = window.crypto.randomUUID();
    setFacts(null); setAmount(''); setConfirmation(false); setOpen(true);
    void refresh();
  };
  useEffect(() => {
    if (!open || busy || !unresolved(facts?.transfer)) return undefined;
    const timer = window.setTimeout(refresh, 5000);
    return () => window.clearTimeout(timer);
  }, [open,busy,facts]);
  const valid = facts?.canAdd && !busy && !disabled && Number(amount) > 0 && Number(amount) <= Number(facts.availableUsdt);
  const submit = async () => {
    if (!valid || sending.current) return;
    sending.current = true; setConfirmation(false); setBusy(true); setError('');
    try {
      const result = await api.addCalculatorMargin({orderId:position.orderId,requestId:requestId.current,
        amountUsdt:amount,positionKey:facts.positionKey});
      if (!active.current) return;
      setFacts(old => ({...old,canAdd:false,transfer:result}));
      // New identity is created only for a new explicit edit after a final result.
      await refresh();
    } catch (failure) {
      if (active.current) { setFacts(null); setError(`${failure.message} Update the data to check the result before trying again.`); }
    } finally { sending.current = false; if (active.current) setBusy(false); }
  };
  const transfer = facts?.transfer;
  return <>
    <Button variant="outlined" disabled={disabled} onClick={start}>Add margin</Button>
    <Dialog open={open} onClose={() => { if (!busy) setOpen(false); }} fullWidth maxWidth="sm">
      <DialogTitle>Add margin · {position.symbol}</DialogTitle>
      <DialogContent dividers><Stack spacing={2}>
        <Typography>{position.direction} · Isolated only. Margin is added from this account's available USDT.</Typography>
        <Typography>{facts?.collateralLabel || 'Current margin'}: <b>{money(facts?.collateralUsdt)}</b></Typography>
        <Typography>Available to add: <b>{money(facts?.availableUsdt)}</b></Typography>
        <Typography>Current liquidation price: {Number(facts?.liquidationPrice) > 0 ? money(facts.liquidationPrice) : '—'}</Typography>
        <TextField label="Add USDT" type="number" value={amount} disabled={busy || !facts?.canAdd}
          onChange={event => { setAmount(event.target.value); requestId.current = window.crypto.randomUUID(); }}
          helperText="The available amount accounts for reserves held by running Grid strategies. Position size and leverage will not change." />
        {Number(amount)>Number(facts?.availableUsdt) ? <Alert severity="warning">The amount exceeds available funds.</Alert> : null}
        {transfer?.status === 'CONFIRMED' ? <Alert severity="success">The exchange confirmed the margin top-up {money(transfer.amountUsdt)}.</Alert> : null}
        {transfer?.status === 'REJECTED' ? <Alert severity="error">The exchange rejected the margin top-up: {transfer.error}</Alert> : null}
        {unresolved(transfer) ? <Alert severity="warning">{transfer.status === 'ACCEPTED' ? 'The exchange accepted the margin top-up. Reconciling the position collateral.' : 'Margin top-up is unconfirmed. Resubmission is blocked until the result is reconciled with the exchange.'}</Alert> : null}
        {facts && !facts.canAdd && !unresolved(transfer) ? <Alert severity="info">Adding margin is currently unavailable: check LIVE permission, available funds and any unresolved margin top-ups on the account.</Alert> : null}
        {error ? <EventNotice severity="error">{error}</EventNotice> : null}
        <Box><Button variant="contained" disabled={!valid} onClick={() => setConfirmation(true)}>Add margin</Button></Box>
      </Stack></DialogContent>
      <DialogActions><Button disabled={busy} onClick={refresh}>{busy ? 'Reconciling…' : 'Refresh data'}</Button><Button disabled={busy} onClick={() => setOpen(false)}>Close</Button></DialogActions>
    </Dialog>
    <ConfirmationDialog open={confirmation} title={`Confirm margin top-up · ${position.symbol}`}
      description={`Add ${money(amount)} to Isolated position ${position.direction}?`}
      details={[`Current margin: ${money(facts?.collateralUsdt)}.`, "The amount will be taken from the selected account's available USDT. Position size, leverage and TP/SL will not change."]}
      confirmLabel="Confirm margin top-up" busy={busy} confirmDisabled={!valid}
      onCancel={() => setConfirmation(false)} onConfirm={submit} />
  </>;
}
