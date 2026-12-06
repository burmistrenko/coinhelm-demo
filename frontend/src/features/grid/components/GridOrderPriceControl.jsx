import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Tooltip, Stack, TextField, Typography } from '@mui/material';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import GridOrderCancelControl from './GridOrderCancelControl';
import { createAccountApi } from '../../../api/client';
const priceLabel = value => String(value).replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1').replace('.', ',');
const pending = value => ['SUBMITTING', 'ACCEPTED', 'UNCERTAIN'].includes(value?.status);
const PENDING_MESSAGE = 'Reconciling the amendment with the exchange…';
export default function GridOrderPriceControl({ order, accountId, accountTitle, runId, symbol, cycleGeneration, onDone, onAddMargin, marginDisabled, fixedPairTarget = false, shiftEnabled = false }) {
  shiftEnabled = shiftEnabled && !order.pair;
  const [open, setOpen] = useState(false), [price, setPrice] = useState('');
  const [result, setResult] = useState(null), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const version = useRef(0);
  const scope = `${accountId}:${runId}:${cycleGeneration}:${order.exchange_order_id}`;
  const payload = { runId, symbol, cycleGeneration, nativeOrderId: String(order.exchange_order_id) };
  useEffect(() => { version.current += 1; setOpen(false); setResult(null); setBusy(false); setError(''); return () => { version.current += 1; }; }, [scope]);
  const waiting = pending(result);
  useEffect(() => {
    if (!waiting) return undefined;
    let alive = true, timer;
    const v = version.current;
    const poll = async () => {
      try {
        const value = await createAccountApi(accountId).gridOrderPrice('status', { ...payload, editId: result.editId });
        if (alive && version.current === v) { setResult(value.status === 'QUOTED' ? null : value); if (value.status !== 'QUOTED') setError(''); if (!pending(value) && value.status !== 'QUOTED') onDone?.(); }
      } catch (e) { if (alive && version.current === v) setError(e.message); }
      if (alive) timer = setTimeout(poll, 2000);
    };
    timer = setTimeout(poll, 2000);
    return () => { alive = false; clearTimeout(timer); };
  }, [scope, waiting, result?.editId]);
  if (!accountId || !cycleGeneration || !order.exchange_order_id || order.role === 'FINAL_CLOSE') return null;
  const run = async action => {
    const v = version.current;
    const previous = result;
    setBusy(true); setError('');
    // A lost apply response must be status-read on the same durable quote ID.
    if (action === 'apply') setResult({ ...previous, status: 'SUBMITTING', message: PENDING_MESSAGE });
    // A new quote (manual or after a margin top-up) invalidates the previous preview at once,
    // so obsolete amounts/Add Margin/Confirm never outlive it; a failed quote leaves it cleared.
    else if (action === 'quote') setResult(null);
    try {
      const value = await createAccountApi(accountId).gridOrderPrice(action, { ...payload, price: price.trim().replace(',', '.'), editId: action === 'apply' ? previous.editId : undefined, acceptLoss: action === 'apply' && previous?.requiresLossConfirmation === true });
      if (version.current === v) { setResult(value); if (value.status === 'DONE' || value.status === 'SETTLED') onDone?.(); }
    } catch (e) { if (version.current === v) setError(e.message); }
    finally { if (version.current === v) setBusy(false); }
  };
  return <>
    <Tooltip title={fixedPairTarget ? "Fixed target: one step from its actual opening price" : shiftEnabled ? "Turn off auto shift to change price manually" : "Change price"}><span><IconButton size="small" sx={{ p: .25 }} disabled={busy || waiting || shiftEnabled || fixedPairTarget} onClick={() => { setPrice(String(order.price)); setResult(null); setError(''); setOpen(true); }} aria-label={`Change price ${order.side === 'Buy' ? 'BUY' : 'SELL'} ${symbol}`}><EditOutlinedIcon sx={{ fontSize: 17 }} /></IconButton></span></Tooltip>
    <GridOrderCancelControl order={order} accountId={accountId} accountTitle={accountTitle} runId={runId} symbol={symbol} cycleGeneration={cycleGeneration} onDone={onDone} shiftEnabled={shiftEnabled} disabled={busy || waiting || open} />
    <Dialog open={open} onClose={() => !busy && setOpen(false)} maxWidth="sm" fullWidth>
      <DialogTitle>Change price {order.side === 'Buy' ? 'BUY' : 'SELL'} · {symbol}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Typography color="text.secondary">{accountTitle || order.pair?.accountTitle || 'Selected trading account'}</Typography>
        <Typography>{order.pair ? `Pair #${String(order.pair.pairId).replaceAll('-', '').slice(0, 8)} · ` : ''}Volume: {order.quantity}. Current price: {priceLabel(order.price)} USDT.</Typography>
        <Typography color="info.main">Market price now: <strong>{Number.isFinite(Number(order.currentPrice)) && Number(order.currentPrice) > 0 ? `${priceLabel(order.currentPrice)} USDT` : 'No current data'}</strong></Typography>
        <TextField label="New price, USDT" value={price} disabled={busy || waiting || shiftEnabled || result?.status === 'DONE'} inputProps={{ inputMode: 'decimal' }} onChange={e => { setPrice(e.target.value); setResult(null); setError(''); }} fullWidth />
        <Typography variant="body2" color="text.secondary">The price stays fixed until the order fills or auto shift is enabled again. Fees, minimum result and exchange limits are checked; BUY also requires available funds and sufficient distance to liquidation. Quantity and other orders do not change. If the order fills during the amendment, its actual result is reconciled.</Typography>
        {shiftEnabled && <Alert severity="info">Autoshift is enabled. Turn it off to manually change the price.</Alert>}
        {result?.status === 'QUOTED' && <Alert severity="info">{priceLabel(result.oldPrice)} → {priceLabel(result.newPrice)} USDT.{result.distanceAfterBuysPct ? ` Calculation after all BUY orders: ${Number(result.distanceBeforeBuysPct ?? result.distanceAfterBuysPct).toLocaleString('en-US', { maximumFractionDigits: 3 })}% → ${Number(result.distanceAfterBuysPct).toLocaleString('en-US', { maximumFractionDigits: 3 })}%.` : ''}{result.riskNonWorsening ? ' The price shift does not increase risk or require additional collateral.' : ''} The change has not been submitted yet.</Alert>}
        {result?.pairEconomics && <Alert severity={result.requiresLossConfirmation ? 'warning' : 'info'}>
          <Typography fontWeight={700}>The result of this pair when executing SELL</Typography>
          <Typography variant="body2">Before fees: {priceLabel(result.pairEconomics.grossUsdt)} USDT.</Typography>
          <Typography variant="body2">BUY fee actual: {priceLabel(result.pairEconomics.buyFeeUsdt)} USDT.</Typography>
          <Typography variant="body2">SELL fee · maker estimate: {priceLabel(result.pairEconomics.sellFeeEstimateUsdt)} USDT.</Typography>
          <Typography fontWeight={700}>The result of the pair after fees: {priceLabel(result.pairEconomics.netEstimateUsdt)} USDT.</Typography>
          <Typography variant="caption">Excludes funding. Covers the entire selected pair at the chosen SELL price; a fill is not guaranteed. Any BNB fee is valued using the current Mark Price.</Typography>
          {result.requiresLossConfirmation && <Typography variant="body2">The price is below the pair's protective threshold ≈ {Number(result.minimumSellPrice).toLocaleString('en-US', { maximumFractionDigits: 8 })} USDT. Minimum NET in settings: {priceLabel(result.pairEconomics.minimumNetUsdt)} USDT. You can explicitly confirm the result shown. Volume and other orders will not change.</Typography>}
        </Alert>}
        {result?.status === 'MARGIN_REQUIRED' && <Alert severity="warning">
          Calculation after all BUY orders: {Number(result.distanceBeforeBuysPct ?? result.distanceAfterBuysPct).toLocaleString('en-US', { maximumFractionDigits: 3 })}% → {Number(result.distanceAfterBuysPct).toLocaleString('en-US', { maximumFractionDigits: 3 })}% at minimum {priceLabel(result.targetPct)}%.
          {' '}For the distance to liquidation of the entire BUY grid: <strong>{priceLabel(result.marginRequiredUsdt)} USDT</strong>. Free: {priceLabel(result.availableUsdt)} USDT. The added margin will remain in the position if the price amendment fails the next check.
          {!result.canAddMargin && ' There are not enough free USDT given the change in order collateral.'}
        </Alert>}
        {result?.riskModel === 'CURRENT_COLLATERAL_ALL_BUYS' && <Typography variant="caption" color="text.secondary">This scenario assumes all BUY orders fill with the position’s current collateral; it is not the current distance to liquidation. Future margin additions are excluded from the model. The order’s existing reserve is not counted twice.</Typography>}
      </Stack></DialogContent>
      <DialogActions><Button onClick={() => setOpen(false)} disabled={busy}>Close</Button>
        {result?.status === 'MARGIN_REQUIRED' && onAddMargin && <Button variant="contained" disabled={busy || marginDisabled || !result.canAddMargin} onClick={() => {
          const v = version.current;
          onAddMargin(result.marginRequiredUsdt, () => { if (version.current === v) return run('quote'); });
        }}>Add margin</Button>}
        {result?.status === 'QUOTED' ? <Button variant="contained" onClick={() => run('apply')} disabled={busy || shiftEnabled} color={result.requiresLossConfirmation ? 'warning' : 'primary'}>{result.requiresLossConfirmation ? (Number(result.pairEconomics?.netEstimateUsdt) < 0 ? "Confirm the pair's loss" : 'Confirm the result of the pair') : 'Confirm change'}</Button>
          : !waiting && result?.status !== 'DONE' && <Button variant="contained" disabled={busy || shiftEnabled || !price.trim()} onClick={() => run('quote')}>{busy ? 'Checking…' : 'Check price'}</Button>}
      </DialogActions>
    </Dialog>
    {/* Outside the Dialog so these sources outlive closing the editor. Stable sources: a cleared
        error retracts its notice; the waiting notice is retracted whenever the edit stops waiting
        (QUOTED/null, terminal with or without message, scope reset). The conditional non-waiting
        source keeps delivered terminal/other messages (unmounting retains them by global policy). */}
    <EventNotice active={Boolean(error)} severity="error">{error}</EventNotice>
    <EventNotice active={waiting} severity="info">{result?.message || PENDING_MESSAGE}</EventNotice>
    {result?.message && !waiting && <EventNotice severity={result.status === 'DONE' ? 'success' : 'info'}>{result.message}</EventNotice>}
  </>;
}
