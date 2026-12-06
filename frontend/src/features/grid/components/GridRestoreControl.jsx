import FormControlLabel from '../../../components/ControlLabel';
import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from '@mui/material';
import { useAccount } from '../../../app/AccountContext';
import { useGridOperations } from './GridOperationsProvider';
import { restorationConfig, restorationPending, restorationStatusLabel } from '../gridRestoration';

const money = (v, digits = 6) => v == null ? '—' : Number(v).toLocaleString('en-US', { maximumFractionDigits: digits });

export default function GridRestoreControl({ row, open, onClose, onDone, disabled = false }) {
  const { api, accountId } = useAccount();
  const operations = useGridOperations();
  const [form, setForm] = useState(null);
  const [result, setResult] = useState(null);
  const [snapshot, setSnapshot] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const version = useRef(0);
  const scope = `${accountId}:${row.run_id}:${row.symbol}:${row.cycle_generation}`;
  const base = { runId: row.run_id, symbol: row.symbol, cycleGeneration: row.cycle_generation };
  const pending = restorationPending(result?.status);
  const quote = result?.quote;

  useEffect(() => {
    const id = ++version.current;
    setForm(null); setResult(null); setSnapshot(null); setError(''); setConfirmed(false);
    if (!open) { setBusy(false); return undefined; }
    setBusy(true);
    (async () => {
      try {
        const state = await api.gridRestore('status', base);
        if (id !== version.current) return;
        if (state.latest && restorationPending(state.latest.status)) {
          setResult(state.latest); setForm(state.latest.config); return;
        }
        const data = await api.gridRestore('inspect', base);
        if (id !== version.current) return;
        setSnapshot(data); setForm(data.defaults);
        if (data.latest?.status === 'REQUOTE') { setResult(data.latest); setForm(data.latest.config); }
      } catch (e) { if (id === version.current) setError(e.message); }
      finally { if (id === version.current) setBusy(false); }
    })();
    return () => { version.current += 1; };
  }, [scope, open]);

  useEffect(() => {
    if (!open || !pending || busy || !result?.restoreId) return undefined;
    let cancelled = false;
    const id = version.current;
    const timer = setTimeout(async () => {
      try {
        const data = await api.gridRestore('status', { ...base, restoreId: result.restoreId });
        if (!cancelled && id === version.current) {
          setResult(data.latest); setConfirmed(false); setError('');
          if (!restorationPending(data.latest?.status)) { operations.refresh(); onDone?.(); }
        }
      } catch (e) { if (!cancelled && id === version.current) { setError(e.message); setResult(old => ({ ...old })); } }
    }, 2500);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [open, pending, busy, result, scope]);

  async function request(action) {
    if (disabled) return;
    const id = ++version.current;
    setBusy(true); setError(''); setConfirmed(false);
    try {
      const payload = action === 'quote' ? { ...base, config: restorationConfig(form) } : { ...base, restoreId: result.restoreId };
      const value = await api.gridRestore(action, payload);
      if (id === version.current) { setResult(value); operations.refresh(); if (action !== 'quote') onDone?.(); }
    } catch (e) {
      if (id === version.current) {
        setError(e.message);
        if (action !== 'quote') setResult(old => ({ ...old, status: 'CHECKING' }));
      }
    } finally { if (id === version.current) setBusy(false); }
  }
  const change = (name, value) => { setForm(old => ({ ...old, [name]: value })); setResult(null); setConfirmed(false); };
  const cancellationRows = result?.cancellations || snapshot?.cancellations || [];
  return <Dialog open={open} onClose={() => { if (!busy) onClose(); }} maxWidth="md" fullWidth>
    <DialogTitle>Restore Grid · {row.symbol}</DialogTitle>
    <DialogContent dividers><Stack spacing={2}>
      {disabled && <Alert severity="info">Management is temporarily unavailable: wait for the current grid operation to complete.</Alert>}
      <Alert severity="info">We continue the original cycle without a new market entry. All previous trades, Lifebuoy pairs, fees and invested margin are saved in the report.</Alert>
      <Typography>Previous budget: {money(row.investment_usdt)} USDT · leverage {money(row.leverage)}×. This is not the available balance. Existing TP {money(row.take_profit_price)} and SL {row.stop_loss_price ? money(row.stop_loss_price) : 'absent'} are saved. You can change them through position management.</Typography>
      {snapshot?.position && <Typography>Now {money(snapshot.position.size)} · average {money(snapshot.position.avgPrice)} · Mark {money(snapshot.position.markPrice)} · liquidation {money(snapshot.position.liqPrice)}.</Typography>}
      {error && <EventNotice severity="error">{error}</EventNotice>}
      {result && <EventNotice severity={result.status === 'DONE' ? 'success' : 'info'}><b>{restorationStatusLabel(result.status)}</b>{result.message ? ` · ${result.message}` : ''}</EventNotice>}
      {pending && <Typography>Reconciliation continues after this window is closed. Submissions with an unknown outcome are not retried; new operations on the account are temporarily blocked.</Typography>}
      {form && <Stack direction="row" useFlexGap flexWrap="wrap" spacing={1.5}>
        {[['quantity', 'Cell quantity'], ['stepPct', 'Step, %'], ['buyCells', 'BUY cells'], ['sellCells', 'SELL cells'], ['minimumNet', 'Minimum cell NET, USDT'], ['maxCapitalUsdt', 'Additional capital limit, USDT'], ['centerPrice', 'Center (empty - by market)']].map(([key, label]) => <TextField key={key} size="small" label={label} value={form[key]} disabled={disabled || busy || pending || result?.status === 'DONE'} onChange={e => change(key, e.target.value)} sx={{ width: { xs: '100%', sm: 'calc(50% - 12px)' } }} />)}
      </Stack>}
      <Typography variant="caption">Saved parameters are used by default. The center is no higher than current Mark, bid or average entry price. At least one cell is reserved for the overall TP. The model checks a minimum 3% distance to liquidation after all BUY fills, including fees and exchange margin tiers. Future funding, profits and sales do not fund the grid.</Typography>
      {cancellationRows.length > 0 && <>
        <Typography fontWeight={800}>Orders to cancel / cancellation outcome</Typography>
        <Table size="small"><TableHead><TableRow>{['Pair', 'Side', 'Price', 'Filled', 'Remaining', 'Status'].map(v => <TableCell key={v}>{v}</TableCell>)}</TableRow></TableHead><TableBody>{cancellationRows.map(o => <TableRow key={o.nativeOrderId}><TableCell>{o.pairId ? `#${o.pairId.slice(0, 8)}` : 'Cell'}</TableCell><TableCell>{o.side}</TableCell><TableCell>{money(o.price)}</TableCell><TableCell>{money(o.executedQuantity)}</TableCell><TableCell>{money(o.remainingQuantity)}</TableCell><TableCell>{o.nativeStatus || (o.status === 'PLANNED' ? 'To cancel' : 'Reconciling')}</TableCell></TableRow>)}</TableBody></Table>
        <Typography variant="caption">Canceling BUY removes only its unfilled remainder. Canceling SELL leaves purchased coins in the position. Fills during cancellation are preserved and included in the next calculation. Pair cancellation does not cancel the overall TP/SL.</Typography>
      </>}
      {quote && <>
        <Typography fontWeight={800}>{quote.requiresCancellation ? 'Preliminary plan - after cancellation a new calculation will be required' : 'Grid restoration plan'}</Typography>
        <Typography>Center {money(quote.center)} · step {money(quote.step)} USDT · position {money(quote.size)} · average {money(quote.average)} · remaining quantity reserved for TP {money(quote.tpReserveQuantity)}.</Typography>
        <Typography>BUY: {quote.prices.join(' · ')}</Typography>
        <Typography>SELL: {quote.sellPrices.join(' · ')}. Each sale is related to the actual original purchase; one cell can consist of several orders.</Typography>
        <Table size="small"><TableBody>{[['Available now', quote.availableUsdt], ['Add Isolated margin', quote.marginUsdt], ['BUY reserve', quote.buyReserveUsdt], ['Fee reserve', quote.feeReserveUsdt], ['Total additional capital', quote.totalUsdt]].map(([label, value]) => <TableRow key={label}><TableCell>{label}, USDT</TableCell><TableCell align="right">{money(value)}</TableCell></TableRow>)}</TableBody></Table>
        <Typography variant="subtitle2">Scenarios with Mark = {money(quote.lowestPrice)} USDT</Typography>
        <Table size="small"><TableHead><TableRow>{['BUY orders filled', 'Quantity', 'Average', 'Liquidation', 'Distance to liquidation'].map(v => <TableCell key={v}>{v}</TableCell>)}</TableRow></TableHead><TableBody>{quote.stages.map(s => <TableRow key={s.filled}><TableCell>{s.filled}</TableCell><TableCell>{money(s.quantity)}</TableCell><TableCell>{money(s.average)}</TableCell><TableCell>{money(s.liquidation)}</TableCell><TableCell>{money(s.distancePct)}%</TableCell></TableRow>)}</TableBody></Table>
        <Typography variant="caption">This is the calculation at the time of verification. Further movement below the lower BUY, future funding and exchange delays are not included in the forecast.</Typography>
        {!quote.affordable && <Alert severity="warning">The calculation exceeds available funds or the selected additional capital limit. Launch blocked.</Alert>}
        {result?.status === 'QUOTED' && <FormControlLabel control={<Checkbox checked={confirmed} disabled={busy} onChange={e => setConfirmed(e.target.checked)} />} label={quote.requiresCancellation ? 'I confirm cancellation of the listed orders. After reconciliation, I will review a fresh calculation.' : 'I confirm the allocation of the remaining quantity, the specified margin top-up and placement of the grid within the original cycle.'} />}
      </>}
    </Stack></DialogContent>
    <DialogActions>
      <Button disabled={busy} onClick={onClose}>Close</Button>
      {form && !pending && result?.status !== 'DONE' && <Button disabled={disabled || busy} onClick={() => request('quote')}>Calculate{result?.status === 'REQUOTE' ? ' after cancellation' : ''}</Button>}
      {result?.status === 'QUOTED' && <Button variant="contained" color={quote?.requiresCancellation ? 'warning' : 'primary'} disabled={disabled || busy || !confirmed || (!quote?.requiresCancellation && !quote?.affordable)} onClick={() => request(quote.requiresCancellation ? 'cancel' : 'apply')}>{quote?.requiresCancellation ? 'Confirm cancellation of pairs' : 'Confirm Grid restoration'}</Button>}
    </DialogActions>
  </Dialog>;
}
