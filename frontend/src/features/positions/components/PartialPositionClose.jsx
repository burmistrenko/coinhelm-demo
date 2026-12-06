import GridManagementOption from '../../grid/components/GridManagementOption';
import PieChartOutlineIcon from '@mui/icons-material/PieChartOutline';
import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Menu, MenuItem, Tooltip, Stack, TextField, Typography } from '@mui/material';
import SettingsOutlinedIcon from '@mui/icons-material/SettingsOutlined';
import { useAccount } from '../../../app/AccountContext';

const activeStates = new Set(['PREPARING', 'SUBMITTING', 'UNCERTAIN', 'OPEN', 'CANCELLING']);
const amount = value => value == null ? '—' : Number(value).toLocaleString('en-US', { maximumFractionDigits: 10 });

export default function PartialPositionClose({ symbol, disabled = false, onDone, trigger = 'button', recoveryOnly = false }) {
  const { api, accountId } = useAccount();
  const [open, setOpen] = useState(false), [quantity, setQuantity] = useState('');
  const [orderType, setOrderType] = useState('Market'), [price, setPrice] = useState('');
  const [operation, setOperation] = useState(null), [history, setHistory] = useState([]);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [checking, setChecking] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const version = useRef(0), scope = `${accountId}:${symbol}`;
  const currentScope = useRef(scope); currentScope.current = scope;
  const inFlight = useRef(false);
  useEffect(() => {
    version.current += 1; setAnchor(null); setOpen(false); setOperation(null); setHistory([]);
    setQuantity(''); setPrice(''); setBusy(false); setChecking(false); setError('');
    return () => { version.current += 1; };
  }, [scope]);
  const pending = checking || activeStates.has(operation?.status);
  // recovery-only access is treated as pending for new input/quote/Apply; polling keeps `pending`.
  const locked = recoveryOnly || pending;
  const valid = Number.isFinite(Number(quantity)) && Number(quantity) > 0
    && (orderType === 'Market' || (Number.isFinite(Number(price)) && Number(price) > 0));

  async function act(action, payload) {
    if (recoveryOnly && (action === 'quote' || action === 'apply')) return;
    if (inFlight.current) return;
    inFlight.current = true;
    const capturedScope = scope, capturedVersion = ++version.current;
    const current = () => currentScope.current === capturedScope && version.current === capturedVersion;
    setBusy(true); setError('');
    if (action === 'apply' || action === 'cancel') setChecking(true);
    try {
      const result = await api.partialClose(action, payload);
      if (!current()) return;
      if (action === 'history') {
        setHistory(result.items);
        setOperation(result.items.find(item => activeStates.has(item.status)) || null);
      } else setOperation(result);
      setChecking(false);
      if (action !== 'quote' && action !== 'history') onDone?.();
    } catch (failure) {
      if (current()) setError(failure.message + ((action === 'apply' || action === 'cancel') ? ' We check the same operation; resending is blocked.' : ''));
    } finally {
      inFlight.current = false;
      if (current()) setBusy(false);
    }
  }
  useEffect(() => {
    if (!open || !pending || !operation?.id || busy) return undefined;
    let cancelled = false;
    const captured = version.current;
    const timer = setTimeout(async () => {
      try {
        const result = await api.partialClose('status', { id: operation.id });
        if (!cancelled && captured === version.current) {
          setOperation(result); setChecking(false); setError('');
          if (!activeStates.has(result.status)) onDone?.();
        }
      } catch (failure) {
        if (!cancelled && captured === version.current) { setError(failure.message); setOperation(old => ({ ...old })); }
      }
    }, 2000);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [open, pending, operation, busy, api, scope]);
  const change = (setter) => event => { version.current += 1; setter(event.target.value.replace(',', '.')); setOperation(null); setError(''); };
  const quote = operation?.quote;
  return <>
    {trigger === 'gear' ? <>
      <Tooltip title="Position management"><span><IconButton size="small" aria-label={`Position management ${symbol}`} disabled={disabled || busy} onClick={event => setAnchor(event.currentTarget)}><SettingsOutlinedIcon fontSize="small" /></IconButton></span></Tooltip>
      <Menu anchorEl={anchor} open={Boolean(anchor)} onClose={() => setAnchor(null)}>
        <MenuItem onClick={() => { setAnchor(null); setOpen(true); act('history', { symbol }); }}>Close part</MenuItem>
      </Menu>
    </> : trigger === 'management' ? <GridManagementOption title="Close part"
      text="Select a quantity to partially close the position. Parameters and confirmation follow in the next dialog."
      icon={PieChartOutlineIcon} color="primary" disabled={disabled || busy}
      onClick={() => { setOpen(true); act('history', { symbol }); }} /> : <Button size="small" variant="outlined" disabled={disabled || busy} onClick={() => { setOpen(true); act('history', { symbol }); }}>Close part</Button>}
    <Dialog open={open} fullWidth maxWidth="sm" onClose={busy ? undefined : () => setOpen(false)}>
      <DialogTitle>Partial closure · {symbol}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
        <Typography>Close LONG by selling and SHORT by buying. The order only reduces the position. Enter the coin quantity to close.</Typography>
        {(busy || locked) && <Alert severity="info">{busy ? 'A request is in progress. Wait for it to finish.' : "An operation is still unfinished. Parameters can't be changed until its outcome is confirmed."}</Alert>}
        {!busy && !locked && !valid && <Alert severity="info">{!(Number.isFinite(Number(quantity)) && Number(quantity) > 0) ? 'Enter a valid quantity greater than zero.' : 'Enter a valid Limit price greater than zero.'}</Alert>}
        <TextField label="Quantity in coins" value={quantity} onChange={change(setQuantity)} disabled={busy || locked} inputMode="decimal" />
        <TextField select label="order type" value={orderType} onChange={change(setOrderType)} disabled={busy || locked}>
          <MenuItem value="Market">Market - at market price</MenuItem><MenuItem value="Limit">Limit—manual price</MenuItem>
        </TextField>
        {orderType === 'Limit' && <TextField label="Limit price, USDT" value={price} onChange={change(setPrice)} disabled={busy || locked} inputMode="decimal" />}
        <Typography variant="body2" color="text.secondary">Market: the actual price depends on fills. Limit: the order remains active until filled or canceled; a marketable limit price may fill immediately.</Typography>
        {error && <Alert severity="error">{error}</Alert>}
        {operation?.message && <Alert severity={operation.status === 'DONE' && Number(operation.executedQuantity) === Number(operation.quantity) ? 'success' : 'info'}>{operation.message}</Alert>}
        {quote && <>
          <Typography>Position: {quote.positionSide === 'Buy' ? 'LONG' : 'SHORT'} · {amount(quote.positionQuantity)}. Selected: <b>{amount(operation.quantity)}</b>. Remaining after full execution: {amount(Number(quote.positionQuantity) - Number(operation.quantity))}.</Typography>
          <Typography>Available for operation: {amount(quote.availableQuantity)} · reserved for other closing orders: {amount(quote.reservedQuantity)}.</Typography>
          <Typography>Price {operation.orderType === 'Market' ? 'from the order book snapshot' : 'Limit'}: {amount(operation.price ?? quote.estimatedPrice)} USDT. PnL assessment of the selected part after the exit fee: <b>{amount(quote.afterExitFeeEstimateUsdt)} USDT</b>.</Typography>
          <Typography variant="caption" color="text.secondary">Excludes entry fees, funding and previous Grid results. The exit is estimated using the taker fee rate{quote.feeSource === 'SAVED_DEMO_PLAN' ? ' from the saved Demo plan; new fee rate not confirmed' : ' of the exchange'}. Snapshot: {new Date(quote.observedAtMs).toLocaleString('en-US')}. {quote.adjustingTakeProfit ? 'Before submission, the existing TP is adjusted to protect the remaining quantity.' : 'The saved TP/SL levels remain in effect.'}</Typography>
          {Number(quote.afterExitFeeEstimateUsdt) < 0 && <Alert severity="warning">The selected quantity has an estimated closing loss. The confirmation below authorizes closing at this loss.</Alert>}
          {operation.status !== 'QUOTED' && <Typography>Executed on the exchange: {amount(operation.executedQuantity)} of {amount(operation.quantity)}.</Typography>}
        </>}
        {!operation && history.length > 0 && <><Typography fontWeight={700}>Latest transactions</Typography>{history.slice(0, 5).map(item => <Typography key={item.id} variant="body2">{new Date(item.createdAt).toLocaleString('en-US')} · {item.orderType} · {item.message || item.status} · filled {amount(item.executedQuantity)} / {amount(item.quantity)}</Typography>)}</>}
      </Stack></DialogContent>
      <DialogActions>
        <Button disabled={busy} onClick={() => setOpen(false)}>Close window</Button>
        {!locked && <Button disabled={busy || !valid} onClick={() => act('quote', { symbol, quantity, orderType, price: orderType === 'Limit' ? price : undefined })}>Calculate</Button>}
        {!recoveryOnly && operation?.status === 'QUOTED' && !checking && <Button color="error" variant="contained" disabled={busy || disabled} onClick={() => act('apply', { id: operation.id })}>Confirm partial closure</Button>}
        {['PREPARING', 'OPEN'].includes(operation?.status) && !checking && <Button disabled={busy} onClick={() => act('cancel', { id: operation.id })}>Cancel unfilled remainder</Button>}
      </DialogActions>
    </Dialog>
  </>;
}
