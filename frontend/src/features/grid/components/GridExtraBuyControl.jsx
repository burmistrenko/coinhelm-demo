import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Tooltip, Typography } from '@mui/material';
import { useAccount } from '../../../app/AccountContext';
import { useGridOperations } from './GridOperationsProvider';
import { extraBuyBlockedReason, extraBuyCashRows } from '../gridExtraBuy';

const money = (value, digits = 4) => Number(value).toLocaleString('en-US', { maximumFractionDigits: digits });
const finalStates = new Set(['DONE', 'ABORTED']);

export default function GridExtraBuyControl({ row, exchange, disabled, nativeOrders, snapshotReady, onDone }) {
  const { api, accountId, account } = useAccount();
  // visible count feedback only for the selected, explicitly DEMO account. Live, unmarked, unknown or
  // missing metadata keep the exact previous field (no error prop, previous helper text).
  const demoCountFeedback = Boolean(account) && account.tradingMode === 'DEMO' && Boolean(accountId) && account.id === accountId;
  const operations = useGridOperations();
  const [open, setOpen] = useState(false);
  const [count, setCount] = useState('1');
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const requestVersion = useRef(0);
  const mounted = useRef(true);
  const scope = `${accountId}:${row.symbol}:${row.cycle_generation}`;
  const reason = extraBuyBlockedReason({ row, exchange, disabled, nativeOrders, snapshotReady });
  const maxCount = Number(row.geometry_parameters?.buyCells ?? Math.floor(Number(row.grid_count) / 2));
  useEffect(() => {
    requestVersion.current += 1; setOpen(false); setResult(null); setBusy(false); setError('');
  }, [scope]);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; requestVersion.current += 1; };
  }, []);
  const current = (version) => mounted.current && version === requestVersion.current;
  const quote = result?.quote;
  const pending = result && result.status !== 'QUOTED' && !finalStates.has(result.status);
  // Unchanged Calculate count predicate, shared with the Demo-only visible field error.
  const countInvalid = !Number.isInteger(Number(count)) || Number(count) < 1 || Number(count) > maxCount;
  const countFieldFeedback = demoCountFeedback
    ? { error: countInvalid, helperText: countInvalid
      ? `Enter a whole number from 1 to ${maxCount}. Fractional, empty or out-of-range values are not accepted. Each BUY size is the current grid cell.`
      : `Whole number from 1 to ${maxCount}. Each BUY size is the current grid cell.` }
    : { helperText: `From 1 to ${maxCount}. Each BUY uses the current Grid cell quantity.` };
  // Demo only, advisory: the EXISTING blocked reason, shown inside the dialog exactly while the
  // Calculate button is rendered (same render condition) and blocked by it. No new predicate; Calculate/Apply
  // disabled props and handlers are unchanged. Live/unmarked/unknown/missing/mismatched metadata: previous UI.
  const demoBlockedNotice = demoCountFeedback && Boolean(reason) && !pending && (!result || result.status === 'QUOTED') ? reason : '';
  // Demo only, read-only: while the same batch is still pending and nothing is in flight, the header
  // trigger only reopens the existing status dialog. It keeps result/batchId/count/error/requestVersion and the
  // running status poll; no quote/apply/onDone/refresh. Busy stays disabled. Only while the dialog is closed (the
  // trigger sits behind the modal otherwise), so the open-dialog trigger state is the previous one. Every other case
  // (and every Live/unmarked/unknown/missing/mismatched account) keeps the previous trigger: disabled by
  // reason/busy/pending and opening a fresh dialog.
  const demoPendingReopen = demoCountFeedback && Boolean(pending) && !busy && !open;
  const triggerDisabled = demoPendingReopen ? false : Boolean(reason) || busy || pending;
  const openTrigger = demoPendingReopen ? () => setOpen(true) : () => { setOpen(true); setError(''); setResult(null); };
  async function calculate() {
    const version = ++requestVersion.current;
    setBusy(true); setError(''); setResult(null);
    try {
      const value = await api.quoteGridExtraBuy({ symbol: row.symbol, count: Number(count), cycleGeneration: row.cycle_generation });
      if (current(version)) setResult(value);
    } catch (e) { if (current(version)) setError(e.message); }
    finally { if (current(version)) setBusy(false); }
  }
  async function apply() {
    const version = ++requestVersion.current;
    setBusy(true); setError('');
    try {
      const value = await operations.withMarginPending(accountId, row.symbol, () => api.applyGridExtraBuy(result.batchId));
      if (current(version)) { setResult(value); onDone?.(); }
    } catch (e) {
      // Preserve the same batch identity across HTTP errors. A timeout never
      // unlocks another Apply or creates a second transfer.
      if (current(version)) {
        setError(`${e.message} Reconciling the result using the operation ID. Resubmission is blocked.`);
        setResult((old) => ({ ...old, status: 'CHECKING' }));
      }
    } finally { if (current(version)) setBusy(false); }
  }
  useEffect(() => {
    if (!pending || !result?.batchId || busy) return undefined;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const value = await api.getGridExtraBuy(result.batchId);
        if (!cancelled) { setResult(value); setError(''); if (finalStates.has(value.status)) { operations.refresh(); onDone?.(); } }
      } catch (e) { if (!cancelled) { setError(e.message); setResult((old) => ({ ...old })); } }
    }, 2500);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [pending, result, busy, api, scope]);
  return <>
    <Tooltip title={reason || 'Add BUY orders below market after a margin top-up'}><span><Button size="small" variant="outlined" disabled={triggerDisabled} onClick={openTrigger}>Extra BUY</Button></span></Tooltip>
    {error && <EventNotice severity="error">{error}</EventNotice>}
    {result?.message && <EventNotice severity={result.status === 'DONE' ? 'success' : 'warning'}>{result.message}</EventNotice>}
    <Dialog open={open} onClose={() => { if (!busy) setOpen(false); }} fullWidth maxWidth="md">
      <DialogTitle>Extra BUY {row.symbol}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Typography>Preserves the distance to liquidation measured at Apply, even if the Mark Price falls to the lowest BUY. Added margin is confirmed first, then limit PostOnly BUY orders are placed.</Typography>
        {busy && <Alert severity="info">We wait for the current grid reconciliation to complete and check the conditions. Waiting for access is up to one minute.</Alert>}
        <TextField label="Number of BUY orders" type="number" value={count} disabled={busy || pending || Boolean(result && result.status !== 'QUOTED')} slotProps={{ htmlInput: { min: 1, max: maxCount, step: 1 } }} {...countFieldFeedback} onChange={(e) => { requestVersion.current += 1; setCount(e.target.value); setResult(null); }} />
        {demoBlockedNotice ? <Alert severity="info">{demoBlockedNotice}</Alert> : null}
        {pending && <Alert severity="info">Reconciling the operation with the exchange. Adding again is blocked. You may close this window.</Alert>}
        {quote && <>
          <Typography>Current quantity: {money(quote.size, 8)} · average {money(quote.average, 8)} · liquidation {money(quote.currentLiquidation, 8)}. {quote.marginBalanceLabel}: {money(quote.marginBalance)} → {money(Number(quote.marginBalance) + Number(quote.marginUsdt))} USDT before additional purchases.</Typography>
          <Typography>Distance to liquidation: <b>{money(quote.targetDistancePct)}%</b> · lowest BUY: <b>{quote.lowestPrice}</b> · step: <b>{quote.step}</b> · quantity per BUY: <b>{quote.quantityPerBuy}</b></Typography>
          <Typography>BUY prices: {quote.prices.join(' · ')}</Typography>
          <Table size="small"><TableBody>
            {[...extraBuyCashRows(quote, 'Available now, USDT'), ['Add to Isolated Margin, USDT', quote.marginUsdt], ['Reserve for BUY orders, USDT', quote.buyReserveUsdt], ['Fee reserve, USDT', quote.feeReserveUsdt], ['Total additional capital, USDT', quote.totalUsdt], ['Balance of available funds, USDT', quote.remainingUsdt]].map(([label, value]) => <TableRow key={label}><TableCell>{label}</TableCell><TableCell align="right">{money(value)}</TableCell></TableRow>)}
          </TableBody></Table>
          <Typography variant="subtitle2">Scenarios with Mark = {quote.lowestPrice}</Typography>
          <Table size="small"><TableHead><TableRow>{['BUY orders filled', 'Quantity', 'Average', 'First SELL¹', 'Liquidation²', 'Distance to liquidation²'].map((s) => <TableCell key={s}>{s}</TableCell>)}</TableRow></TableHead><TableBody>{quote.stages.map((stage) => <TableRow key={stage.filled}><TableCell>{stage.filled}</TableCell><TableCell>{stage.quantity}</TableCell><TableCell>{money(stage.average, 8)}</TableCell><TableCell>{stage.firstSell}</TableCell><TableCell>{money(stage.liquidation, 8)}</TableCell><TableCell>{money(stage.distancePct)}%</TableCell></TableRow>)}</TableBody></Table>
          <Typography variant="caption">¹ Estimated lower SELL level using current fees and NET floor; the actual ladder accounts for occupied levels and a separate TP. Average price and SELL change after BUY fills. ² Projection using exchange margin tiers, with a buffer for rounding and fees; future funding and moves below the lowest BUY are not covered. Initial margin for additional buys is not deducted from the protection reserve.</Typography>
          {!quote.affordable && <Alert severity="warning">Insufficient available USDT. Reduce the number of BUY orders and recalculate.</Alert>}
        </>}
      </Stack></DialogContent>
      <DialogActions><Button disabled={busy} onClick={() => setOpen(false)}>Close</Button>
        {!pending && (!result || result.status === 'QUOTED') && <Button disabled={busy || countInvalid || Boolean(reason)} onClick={calculate}>Calculate</Button>}
        {result?.status === 'QUOTED' && <Button variant="contained" disabled={busy || !quote?.affordable || Boolean(reason)} onClick={apply}>{busy ? 'Checking…' : 'Apply — add margin and BUY'}</Button>}
      </DialogActions>
    </Dialog>
  </>;
}
