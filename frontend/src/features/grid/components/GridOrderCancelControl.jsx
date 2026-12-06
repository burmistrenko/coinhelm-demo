import { cancellationOutcome } from '../gridCancellationOutcome';
import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Stack, Tooltip, Typography, TextField } from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import { createAccountApi } from '../../../api/client';
const priceLabel = value => String(value).replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1').replace('.', ',');
const pending = value => ['SUBMITTING', 'ACCEPTED', 'UNCERTAIN'].includes(value?.status);
const PENDING_MESSAGE = 'Reconciling cancellation with the exchange…';
const SHIFT_TRANSFER_MESSAGE = 'Turn off auto shift to transfer volume to the selected SELL cell.';
// Drops only a nonpending, nonterminal quote; pending/accepted/uncertain recovery and terminal results stay.
const dropQuote = value => (value?.status === 'QUOTED' ? null : value);
export default function GridOrderCancelControl({ order, accountId, accountTitle, runId, symbol, cycleGeneration, onDone, disabled, shiftEnabled = false }) {
  const [open, setOpen] = useState(false), [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [destination, setDestination] = useState('TP'), [target, setTarget] = useState('');
  const [targets, setTargets] = useState([]), [choicesBusy, setChoicesBusy] = useState(false);
  const [busyAction, setBusyAction] = useState('');
  const selectionVersion = useRef(0);
  const destinationRef = useRef(destination);
  destinationRef.current = destination;
  const optionsVersion = useRef(0);
  const version = useRef(0);
  const scope = `${accountId}:${runId}:${cycleGeneration}:${order.exchange_order_id}`;
  const payload = { runId, symbol, cycleGeneration, nativeOrderId: String(order.exchange_order_id) };
  useEffect(() => { version.current += 1; setOpen(false); setResult(null); setBusy(false); setError(''); setChoicesBusy(false); return () => { version.current += 1; }; }, [scope]);
  // Active autoshift blocks transfer to another SELL cell (existing backend policy): drop the
  // selected target and any nonpending SELL quote; a late quote response is rejected via selectionVersion.
  useEffect(() => {
    if (!shiftEnabled || destination !== 'SELL') return;
    selectionVersion.current += 1; setTarget(''); setResult(dropQuote);
  }, [shiftEnabled, destination]);
  const waiting = pending(result);
  const terminal = ['DONE', 'SETTLED'].includes(result?.status);
  const side = order.side === 'Buy' ? 'BUY' : 'SELL';
  const sellTransfer = (dest = destination) => side === 'SELL' && dest === 'SELL';
  const targetListed = targets.some(t => String(t.nativeOrderId) === target);
  // A quote/apply needs a target that is still in the latest listed choices (a fresh quote may replace them).
  const applyBlocked = !target || !targetListed || shiftEnabled || choicesBusy;
  const quoteBlocked = applyBlocked;
  useEffect(() => {
    if (!waiting) return undefined;
    let alive = true, timer; const v = version.current;
    const poll = async () => {
      try {
        const value = await createAccountApi(accountId).gridOrderCancel('status', { ...payload, cancelId: result.cancelId });
        if (alive && version.current === v) { setResult(value.status === 'QUOTED' ? null : value); if (value.status !== 'QUOTED') setError(''); if (!pending(value) && value.status !== 'QUOTED') onDone?.(); }
      } catch (e) { if (alive && version.current === v) setError(e.message); }
      if (alive) timer = setTimeout(poll, 2000);
    };
    timer = setTimeout(poll, 2000);
    return () => { alive = false; clearTimeout(timer); };
  }, [scope, waiting, result?.cancelId]);
  const loadChoices = async () => {
    // Read-only refresh: a previously selected target stops being valid; explicit reselection is
    // required even if the same cell comes back. Only a current SELL-destination quote is invalidated;
    // TP/Market quotes (and a possibly stale callback) are left untouched.
    const v = version.current, seq = ++optionsVersion.current;
    if (destinationRef.current === 'SELL') { selectionVersion.current += 1; setResult(dropQuote); }
    setTarget(''); setTargets([]); setChoicesBusy(true);
    try {
      const value = await createAccountApi(accountId).gridOrderCancel('options', payload);
      if (version.current === v && optionsVersion.current === seq) setTargets(value.targets || []);
    } catch (e) { if (version.current === v && optionsVersion.current === seq) setError(e.message); }
    finally { if (version.current === v && optionsVersion.current === seq) setChoicesBusy(false); }
  };
  const run = async (action, selection = {}) => {
    const v = version.current, previous = result, selected = selectionVersion.current;
    if (action === 'apply' && previous?.status !== 'QUOTED') return;
    if (sellTransfer(selection.destination ?? destination) && (action === 'quote' ? quoteBlocked : applyBlocked)) return;
    setBusyAction(action); setBusy(true); setError('');
    if (action === 'apply') setResult({ ...previous, status: 'SUBMITTING', message: PENDING_MESSAGE });
    try {
      const value = await createAccountApi(accountId).gridOrderCancel(action, { ...payload, destination, destinationNativeOrderId: target || undefined, ...selection, cancelId: action === 'apply' ? previous.cancelId : undefined });
      if (version.current === v) { const current = action !== 'quote' || selectionVersion.current === selected; if (current) setResult(value); if (current && value.destination?.targets) setTargets(value.destination.targets); if (['DONE', 'SETTLED'].includes(value.status)) onDone?.(); }
    } catch (e) { if (version.current === v && (action !== 'quote' || selectionVersion.current === selected)) setError(e.message); }
    finally { if (version.current === v) { setBusy(false); setBusyAction(''); } }
  };
  return <>
    <Tooltip title="Cancel order"><span><IconButton size="small" color="error" sx={{ p: .25 }} disabled={disabled || busy || waiting} aria-label={`Cancel order ${side} ${symbol}`} onClick={() => { setOpen(true); setResult(null); setError(''); setDestination('TP'); setTarget(''); setTargets([]); selectionVersion.current += 1; if (side === 'SELL') loadChoices(); else run('quote', { destination: 'TP', destinationNativeOrderId: undefined }); }}><CloseIcon sx={{ fontSize: 17 }} /></IconButton></span></Tooltip>
    {/* Outside the Dialog so these sources outlive closing it. Stable sources: a cleared error
        retracts its notice; the waiting notice is retracted whenever the cancel stops waiting
        (QUOTED/null, terminal with or without message, scope reset). The conditional non-waiting
        source keeps delivered terminal/other messages (unmounting retains them by global policy). */}
    <EventNotice active={Boolean(error)} severity="error">{error}</EventNotice>
    <EventNotice active={waiting} severity={waiting ? cancellationOutcome(result).severity : 'warning'}>{waiting ? `${cancellationOutcome(result).label}. ${result.message || PENDING_MESSAGE}` : ''}</EventNotice>
    {result?.message && !waiting && <EventNotice severity={cancellationOutcome(result).severity}>{cancellationOutcome(result).label}. {result.message}</EventNotice>}
    <Dialog open={open} onClose={() => busyAction !== 'apply' && setOpen(false)} maxWidth="sm" fullWidth>
      <DialogTitle>Cancel order {side} · {symbol}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Typography color="text.secondary">{accountTitle || 'Selected trading account'}</Typography>
        <Typography>{order.pair ? `Pair #${String(order.pair.pairId).replaceAll('-', '').slice(0, 8)} · ` : ''}Price: {priceLabel(order.price)} USDT. Quantity: {priceLabel(order.quantity)}.</Typography>
        {side === 'SELL' && <>
          <TextField select SelectProps={{ native: true }} label="How to handle the unsold remainder" value={destination} disabled={busyAction === 'apply' || waiting || ['DONE', 'SETTLED'].includes(result?.status)} onChange={e => { selectionVersion.current += 1; setDestination(e.target.value); setResult(null); setError(''); }}>
            <option value="TP">Allocate to overall Take Profit</option>
            <option value="SELL">To another SELL cell</option>
            <option value="MARKET">Sell at market now</option>
          </TextField>
          {destination === 'SELL' && <TextField select SelectProps={{ native: true }} slotProps={{ inputLabel: { shrink: true } }} label="SELL cell" value={target} disabled={busyAction === 'apply' || waiting || terminal || choicesBusy || shiftEnabled || !targets.length} onChange={e => { selectionVersion.current += 1; setTarget(e.target.value); setResult(null); setError(''); }} helperText={shiftEnabled ? SHIFT_TRANSFER_MESSAGE : choicesBusy ? 'Loading current SELL cells...' : targets.length ? 'The remaining quantity will be placed as a separate order at this price. The original buy and fees are preserved. Disable auto shift before moving it.' : 'There are currently no other confirmed SELL cells.'}>
            <option value="">Select SELL cell</option>{targets.map(t => <option key={t.nativeOrderId} value={t.nativeOrderId}>{priceLabel(t.price)} USDT · {priceLabel(t.quantity)}</option>)}
          </TextField>}
          {destination === 'SELL' && <Button size="small" disabled={choicesBusy || busy || waiting} onClick={loadChoices}>Update SELL List</Button>}
          <Typography variant="body2">{destination === 'TP' ? 'The volume will remain in the position. The bot will recalculate the total TP so that it covers the unsold balance.' : destination === 'SELL' ? 'The price and volume of the selected existing order do not change. The transferred volume receives its SELL at the same price, maintaining the source of purchase and fees.' : 'After cancellation is confirmed, sell only the actual unsold remainder with a reduce-only Market order. The fill price may differ from the estimate; profit is not guaranteed. No new BUY is created to replace this sale.'}</Typography>
          {destination === 'MARKET' && result?.status === 'QUOTED' && result?.destination?.estimatedPrice && <Alert severity={Number(result.destination.estimatedNetUsdt) >= 0 ? 'info' : 'warning'}>
            Price estimate: {priceLabel(result.destination.estimatedPrice)} USDT. Estimated result for this part of the position after entry and exit fees: {Number(result.destination.estimatedNetUsdt).toLocaleString('en-US', { maximumFractionDigits: 4 })} USDT. Uses the average position price; funding and price changes after this calculation are excluded.
          </Alert>}
        </>}
        <Typography variant="body2">Only the unfilled remainder of the selected order is canceled. Existing fills are preserved and the position’s TP/SL remain active.</Typography>
        <Alert severity="warning">{order.pair ? 'After confirmed cancellation, this pair will stop. The unsold balance will be processed using the selected method. The transferred volume will be serviced separately from the stopped pair. Other pairs will continue to work.' : 'The canceled remainder will not be placed again. Extra SELL is disabled until this cycle ends; other orders continue working. Any filled BUY quantity follows the usual Grid rules.'}</Alert>
        {busyAction === 'quote' && <Alert severity="info">Reviewing the selected option. You can change how the remainder is handled; cancellation and sale have not been submitted.</Alert>}
        {result?.status === 'QUOTED' && <Alert severity="info">The exchange confirmed the order. Filled: {priceLabel(result.executedQuantity)}; to cancel: {priceLabel(result.remainingQuantity)}. The cancellation request has not yet been sent.</Alert>}
      </Stack></DialogContent>
      <DialogActions><Button onClick={() => setOpen(false)} disabled={busyAction === 'apply'}>Close</Button>
        {result?.status === 'QUOTED' ? <Button color="error" variant="contained" disabled={busy || (sellTransfer() && applyBlocked)} onClick={() => run('apply')}>{side === 'SELL' && destination === 'MARKET' ? 'Cancel SELL and sell the rest' : side === 'SELL' && destination === 'SELL' ? 'Cancel SELL and reallocate the remainder' : 'Confirm order cancellation'}</Button>
          : !waiting && !['DONE', 'SETTLED'].includes(result?.status) && <Button color="error" disabled={busy || (sellTransfer() && quoteBlocked)} onClick={() => run('quote')}>{busy ? 'Checking…' : 'Check order'}</Button>}
      </DialogActions>
    </Dialog>
  </>;
}
