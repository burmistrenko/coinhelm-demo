import { useEffect, useState } from 'react';
import { Alert, Box, Button, Card, CardContent, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Typography } from '@mui/material';
import { gridPositionState } from '../gridPositionControl';

const money = (value, digits = 2) => Number.isFinite(Number(value)) ? Number(value).toLocaleString('en-US', { maximumFractionDigits: digits }) : '—';
const money2 = (value) => Number.isFinite(Number(value)) ? Number(value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '—';
const signedMoney2 = (value) => value != null && String(value).trim() !== '' && Number.isFinite(Number(value))
  ? `${Number(value) > 0 ? '+' : Number(value) < 0 ? '−' : ''}${money2(Math.abs(Number(value)))} USDT`
  : '—';

const SYMBOL_ACTION_COPY = {
  KEEP: {
    title: 'Keep position', color: 'warning', confirm: 'Keep position',
    lead: 'Grid for this coin will stop, but the open position will not be closed.',
    points: [
      'All active BUY/SELL cells in the Grid will be canceled.',
      'Previously configured TP/SL will be retained. If protection has been turned off, it will not appear automatically.',
      "New Grid cycles for a coin are no longer created. The position's outcome will continue to change with the market.",
    ],
  },
  STOP: {
    title: 'Stop and close', color: 'error', confirm: 'Stop and close at market',
    lead: 'Grid and the open position on this coin will be closed.',
    points: [
      'Active BUY/SELL Grid cells will be canceled.',
      'The remainder of the position will be closed with a reduce-only Market order.',
      'A new position on this coin will not be opened automatically. The exact result will appear after execution and reconciliation of the exchange.',
    ],
  },
  STOP_GRID: {
    title: 'Stop Grid', color: 'error', confirm: 'Stop Grid',
    lead: 'The grid for this coin will be stopped.',
    points: [
      'Active BUY/SELL Grid cells will be canceled.',
      'If there is a position left after cancellation, it will be closed with a reduce-only Market order.',
    ],
  },
  RESTART: {
    title: 'Close and restart', color: 'info', confirm: 'Close and start a new cycle',
    lead: 'The current grid will be closed, after which CoinHelm will try to create a new Grid from the fresh price.',
    points: [
      'Active BUY/SELL cells are canceled, the current position is closed with a reduce-only Market order.',
      'Only after closing is confirmed is a new calculation performed using current data, followed by a new cycle with a new Market entry.',
      'The price, volume and boundaries of the new cycle will change. If a fresh calculation does not pass the check, there will be no re-entry.',
    ],
  },
};

export default function GridSymbolActionDialog({
  kind, symbol, positionState, keepProtection, onEditProtection, editProtectionReason, focusEditProtection = false, quoteTarget = symbol, readQuote, busy, disabled, actionError, onCancel, onConfirm,
}) {
  const [refreshCount, setRefreshCount] = useState(0);
  const [quote, setQuote] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(kind !== 'KEEP');
  const quotedPositionState = gridPositionState(quote?.quantity);
  const stopPositionState = quotedPositionState === 'UNKNOWN' ? positionState : quotedPositionState;
  const copy = SYMBOL_ACTION_COPY[kind === 'STOP' && stopPositionState !== 'OPEN' ? 'STOP_GRID' : kind];
  const keepUnavailable = kind === 'KEEP' && positionState !== 'OPEN';

  function refresh() {
    setLoading(true);
    setQuote(null);
    setError('');
    setRefreshCount(value => value + 1);
  }

  useEffect(() => {
    if (kind === 'KEEP') return undefined;
    let current = true;
    readQuote(quoteTarget)
      .then(result => {
        if (!current) return;
        if (result.status === 'UNCONFIRMED') setError(result.message || 'The exchange did not confirm the data.');
        else setQuote(result);
      })
      .catch(error => { if (current) setError(error.message); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [kind, quoteTarget, readQuote, refreshCount]);

  return <Dialog open onClose={busy ? undefined : onCancel} fullWidth maxWidth="sm">
    <DialogTitle>{copy.title} · {symbol}</DialogTitle>
    <DialogContent dividers>
      {keepUnavailable ? <Alert severity="warning">{positionState === 'FLAT'
        ? 'There is no longer an open position. To cancel orders, select Stop Grid.'
        : 'The presence of an open position has not yet been confirmed.'}</Alert> : <>
        <Alert severity={copy.color} sx={{ mb: 1.5 }}>{copy.lead}</Alert>
        <Box component="ul" sx={{ mt: 0, mb: 2, pl: 2.5 }}>
          {copy.points.map((text) => <Typography component="li" variant="body2" key={text} sx={{ mb: .75 }}>{text}</Typography>)}
        </Box>
      </>}
      {kind === 'KEEP' && !keepUnavailable && keepProtection ? <Alert severity={keepProtection.hasTp ? 'info' : 'warning'} sx={{ mb: 2 }}>
        <Typography>Take Profit: {keepProtection.tp}</Typography>
        <Typography>Stop Loss: {keepProtection.sl}</Typography>
        <Typography variant="body2">{keepProtection.description || 'Protection is managed by CoinHelm and requires its trading worker to be running and connected to the exchange. No separate TP/SL order is placed on the exchange.'}</Typography>
        {!keepProtection.hasTp ? <Typography fontWeight={700}>Take Profit is disabled. After removing the cells, there will be no automatic exit on profit.</Typography> : null}
        {onEditProtection ? <Button color="inherit" autoFocus={focusEditProtection === true && !busy && !disabled} disabled={Boolean(busy)} onClick={onEditProtection}>Adjust TP/SL before stopping</Button>
          : editProtectionReason ? <Typography variant="body2" sx={{ mt: .5 }}>{editProtectionReason}</Typography> : null}
      </Alert> : null}
      {kind === 'KEEP' ? !keepUnavailable && <Card variant="outlined"><CardContent sx={{ textAlign: 'center' }}>
        <Typography variant="overline" color="text.secondary" fontWeight={900}>Cancellation costs</Typography>
        <Typography variant="h3" fontWeight={1000} sx={{ mt: .5 }}>0 USDT</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>The position remains open, so no closing fee is incurred now. Its PnL continues to change. Funding and fees on later TP/SL fills are accounted for separately.</Typography>
      </CardContent></Card> : <>
      <Typography fontWeight={900} sx={{ mb: 1 }}>Estimation of the result at closing now</Typography>
      {loading ? <Box sx={{ py: 3, display: 'grid', placeItems: 'center' }}><CircularProgress size={28} /></Box> : null}
      {error ? <Alert severity="warning" sx={{ mb: 1.5 }}>Calculation is currently unavailable: {error}. The command can still be executed, but the exact result will be known only after execution.</Alert> : null}
      {quote ? <Card variant="outlined" sx={{ borderColor: Number(quote.totalNetUsdt) < 0 ? 'error.main' : Number(quote.totalNetUsdt) > 0 ? 'success.main' : 'divider' }}><CardContent>
        <Box sx={{ textAlign: 'center', py: 1.5 }}>
          <Typography variant="overline" color="text.secondary" fontWeight={900}>Result with complete closure now</Typography>
          <Typography
            variant="h3"
            fontWeight={1000}
            color={Number(quote.totalNetUsdt) < 0 ? 'error.main' : Number(quote.totalNetUsdt) > 0 ? 'success.main' : 'text.primary'}
            sx={{ mt: .25, lineHeight: 1 }}
          >
            {signedMoney2(quote.totalNetUsdt)}
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            Result from all current-cycle fills, including fees and funding actually paid, plus an order-book estimate for closing the remainder, less the exit fee.
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: .5 }}>
            The total uses exact amounts; the breakdown below rounds each line separately to cents.
          </Typography>
        </Box>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(3,minmax(0,1fr))' }, gap: 1.5, mt: 1.5, pt: 1.5, borderTop: '1px solid', borderColor: 'divider' }}>
          <Box><Typography variant="caption" color="text.secondary">Cycle after paid fees and funding</Typography><Typography fontWeight={900}>{signedMoney2(quote.gridProfitUsdt)}</Typography></Box>
          <Box><Typography variant="caption" color="text.secondary">Open position after fees</Typography><Typography fontWeight={900} color={Number(quote.positionNetUsdt) >= 0 ? 'success.main' : 'error.main'}>{signedMoney2(quote.positionNetUsdt)}</Typography></Box>
          <Box><Typography variant="caption" color="text.secondary">Estimated market exit price</Typography><Typography fontWeight={900}>{quote.exitVwap == null ? 'no position' : money(quote.exitVwap, 8)}</Typography></Box>
        </Box>
        <Box sx={{ mt: 1.5, p: 1.25, bgcolor: 'action.hover', borderRadius: 1 }}>
          <Typography variant="caption" color="text.secondary" display="block">
            Realized result from closing fills before fees: {signedMoney2(quote.realizedGrossUsdt)} · actual fees paid across the entire cycle: {money2(quote.paidFeesUsdt)} USDT · funding: {signedMoney2(quote.fundingUsdt)}.
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block">
            PnL from the open position before the exit fee: {signedMoney2(quote.positionGrossUsdt)} · estimated exit taker fee: −{money2(quote.estimatedExitFeeUsdt)} USDT. Entry fees are already taken into account in history and are not deducted again.
          </Typography>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: .5 }}>
            {quote.feeValuation?.marks?.BNB ? `BNB fees are valued at the current BNB/USDT Mark Price of ${quote.feeValuation.marks.BNB.price}. ` : ''}Quantity {money(quote.quantity, 8)} · {quote.exitVwap == null ? 'exchange reconciliation' : 'exchange order book'} on {new Date(Number(quote.observedAtMs)).toLocaleTimeString('en-US')}. Future funding and changes in the Market exit price after this calculation are excluded.
          </Typography>
        </Box>
      </CardContent></Card> : null}
      </>}
      {actionError ? <Alert severity="error" sx={{ mt: 1.5 }}>{actionError}</Alert> : null}
    </DialogContent>
    <DialogActions sx={{ px: 3, py: 2, flexWrap: 'wrap' }}>
      <Button onClick={onCancel} disabled={Boolean(busy)}>Cancel</Button>
      {kind !== 'KEEP' ? <Button variant="outlined" onClick={refresh} disabled={loading || Boolean(busy)}>Update calculation</Button> : null}
      <Button variant="contained" color={copy.color} onClick={onConfirm} disabled={disabled || keepUnavailable || (kind !== 'KEEP' && loading) || Boolean(busy)}>{kind === 'KEEP' && keepProtection && !keepProtection.hasTp ? 'Leave without Take Profit' : copy.confirm}</Button>
    </DialogActions>
</Dialog>;
}
