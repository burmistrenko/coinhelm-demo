import { alpha } from '@mui/material/styles';
import LifebuoyCancelControl from './LifebuoyCancelControl';
import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Card, CardContent, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography } from '@mui/material';
import { createAccountApi } from '../../../api/client';
import { scopedPairs, pairTotals, pairStatusLabel, pairReference, sortPairHistory, pairLegValues, pairResultMissing, lifebuoyMonitoringStatus } from '../lifebuoyReports';

export const pairMoney = (value, pair) => value == null ? pairResultMissing(pair) : `${Number(value) > 0 ? '+' : ''}${Number(value).toLocaleString('en-US', { maximumFractionDigits: 8 })}`;
const price = (value) => value == null ? '—' : String(value).replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1').replace('.', ',');
const time = (value) => value ? new Date(Number(value)).toLocaleString('en-US') : '—';
const fees = (row) => row.feeByAsset ? Object.entries(row.feeByAsset).map(([a, v]) => `${v} ${a}`).join(' + ') : pairResultMissing(row) === '—' ? '—' : 'Unconfirmed';

export function useLifebuoyHistory(accountIds, enabled = true) {
  const scope = [...new Set(accountIds.filter(Boolean).map(String))].sort().join('|');
  const [snapshots, setSnapshots] = useState({});
  const [errors, setErrors] = useState({});
  const [pending, setPending] = useState([]);
  const sequence = useRef(0);
  useEffect(() => {
    const version = ++sequence.current;
    if (!enabled || !scope) { setPending([]); return undefined; }
    const ids = scope.split('|');
    const inFlight = new Set();
    const refresh = () => ids.forEach(async (id) => {
      if (inFlight.has(id)) return;
      inFlight.add(id);
      setPending((old) => [...new Set([...old, id])]);
      try {
        const value = await createAccountApi(id).getGridLifebuoyHistory(id);
        if (sequence.current !== version) return;
        setSnapshots((old) => ({ ...old, [id]: value.items || [] }));
        setErrors((old) => { const next = { ...old }; delete next[id]; return next; });
      } catch (e) { if (sequence.current === version) setErrors((old) => ({ ...old, [id]: e.message })); }
      finally {
        inFlight.delete(id);
        if (sequence.current === version) setPending((old) => old.filter((item) => item !== id));
      }
    });
    setPending(ids); refresh();
    const timer = setInterval(() => { if (document.visibilityState !== 'hidden') refresh(); }, 30000);
    return () => { sequence.current += 1; clearInterval(timer); };
  }, [scope, enabled]);
  const ids = scope ? scope.split('|') : [];
  return { accountIds: ids, rows: scopedPairs(ids.flatMap((id) => snapshots[id] || []), ids),
    loading: enabled && ids.some((id) => !Object.hasOwn(snapshots, id) && !errors[id]),
    refreshing: pending.some((id) => ids.includes(id)), errors: ids.filter((id) => errors[id]).map((id) => `${id}: ${errors[id]}`) };
}

export function PairLeg({ pair, side }) {
  const buy = side === 'Buy';
  const actual = buy ? pair.buyPrice : pair.sellPrice;
  const limit = buy ? pair.buyLimitPrice : pair.sellLimitPrice;
  const requested = buy ? pair.requestedBuyPrice : pair.requestedSellPrice;
  const filled = buy ? pair.acquiredQuantity : pair.soldQuantity;
  const missing = filled != null && Number(filled) === 0 ? 'no fills' : 'price not confirmed';
  return <Stack spacing={0.25} sx={{ minWidth: 125 }}>
    <Typography variant="body2">{buy ? 'Purchased' : 'Sold'}: {actual == null ? missing : `${price(actual)} USDT`}</Typography>
    {!['GRID_CELL','GRID_RESIDUAL'].includes(pair.pairType) ? <Typography variant="caption" color="text.secondary">{limit != null
      ? `Limit ${buy ? 'BUY' : 'SELL'}: ${price(limit)} USDT`
      : requested != null ? `Plan ${buy ? 'BUY' : 'SELL'}: ${price(requested)} USDT · order not confirmed`
        : `${buy ? 'BUY' : 'SELL'} price not yet determined`}</Typography> : null}
  </Stack>;
}

function PairTableLeg({ pair, side, planned = false }) {
  const values = pairLegValues(pair, side, planned);
  return <TableCell sx={{ whiteSpace: 'nowrap' }}>{values.text || `${price(values.quantity)} × ${price(values.price)}`}</TableCell>;
}

export function LifebuoyMonitorHealth({ pair }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 5000);
    return () => clearInterval(timer);
  }, []);
  const health = lifebuoyMonitoringStatus(pair, now);
  return health ? <Alert severity={health.severity}>{health.message}</Alert> : null;
}

export function PairDetails({ pair, onClose }) {
  return <Dialog open={Boolean(pair)} onClose={onClose} fullWidth maxWidth="md"><DialogTitle>{pair?.pairType === 'GRID_RESIDUAL' ? 'Closing the remainder of the Grid' : `Pair ${pairReference(pair)}`} · {pair?.symbol}</DialogTitle>
    <DialogContent>{pair && <Stack spacing={1.5}>
      <Typography>{pair.accountTitle} · {pair.exchange} · {pairStatusLabel(pair.status, pair)}</Typography>
      <Typography>{pair.pairType === 'GRID_RESIDUAL' ? 'Closing' : 'Pair'}: {pairReference(pair)}. Cycle: {Number(pair.cycleNumber) + 1}. Time: {time(pair.closedAt)}{pair.timeBasis !== 'NATIVE_EXECUTIONS' ? ' (from the activity log; exchange timestamp unconfirmed)' : ''}.</Typography>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={3}><PairLeg pair={pair} side="Buy" /><PairLeg pair={pair} side="Sell" /></Stack>
      {pair.pairType !== 'GRID_RESIDUAL' ? <>      <Typography>{['GRID_CELL','GRID_RESIDUAL'].includes(pair.pairType) ? 'order prices' : 'Plan when created'}: {pair.entrySide === 'Sell'
        ? `SELL ${price(pair.requestedSellPrice)} → BUY ${price(pair.requestedBuyPrice)}`
        : `BUY ${price(pair.requestedBuyPrice)} → SELL ${price(pair.requestedSellPrice)}`} USDT.</Typography></> : null}
      <Typography>{pair.pairType === 'GRID_RESIDUAL' ? 'Closing quantity' : 'Pair quantity'}: {price(pair.requestedQuantity)}. Purchased {price(pair.acquiredQuantity)}, sold {price(pair.soldQuantity)}, remainder {price(pair.remainingQuantity)}.</Typography>
      <Typography>{pair.pairType === 'GRID_RESIDUAL' ? 'Before fees' : 'Pair Gross'}: {pairMoney(pair.pairGrossUsdt, pair)} USDT. fees: {fees(pair)}.</Typography>
      <Typography fontWeight={800}>{pair.pairType === 'GRID_RESIDUAL' ? 'Remaining quantity NET before funding' : 'Pair NET before funding'}: {pairMoney(pair.pairNetBeforeFundingUsdt, pair)} USDT</Typography>
      <Typography>Exchange closing PnL: {pairMoney(pair.nativeRealizedPnlUsdt, pair)} USDT. This is a separate accounting method and cannot be added to the NET pair.</Typography>
      {pair.feeMarks && Object.keys(pair.feeMarks).length > 0 && <Typography>Recalculation of fees: {Object.entries(pair.feeMarks).map(([a, v]) => `${a}/USDT ${v}`).join(' · ')}. Valuation recorded {time(pair.feeValuedAtMs)}; this is not the historical conversion price.</Typography>}
      {!['GRID_CELL','GRID_RESIDUAL'].includes(pair.pairType) ? <LifebuoyMonitorHealth pair={pair} /> : null}
      {pair.observation && <Typography variant="caption">Latest BUY reconciliation: {time(pair.observation.buyObservedAtMs)}; SELL: {time(pair.observation.sellObservedAtMs)}.</Typography>}
      {['buy', 'sell'].map((side) => <Stack key={side}><Typography variant="subtitle2">fills {side.toUpperCase()}</Typography>
        {pair.executions?.[side]?.length ? pair.executions[side].map((f) => <Typography key={f.executionId} variant="body2">Quantity {f.quantity} · sum {f.quoteQuantity} USDT · fee {f.fee} {f.feeAsset} · {time(f.timeMs)}</Typography>) : <Typography variant="body2">Detailed executions are not saved. The execution price is not substituted from the plan.</Typography>}
      </Stack>)}
      {pair.message && <Alert severity="info">{pair.pairType === 'GRID_RESIDUAL' && pair.status === 'COMPLETE'
        ? `Closing the rest of the grid: ${pair.sourceOrderIds?.length ?? '—'} entry, ${pair.closingOrderIds?.length ?? '—'} closing orders. The results of previously completed pairs (${pair.excludedCompletedPairs ?? '—'}) are taken into account separately.`
        : pair.message}</Alert>}
      {!['GRID_CELL','GRID_RESIDUAL'].includes(pair.pairType) ? <LifebuoyCancelControl pair={pair} /> : null}
      <Alert severity="info">{['GRID_CELL','GRID_RESIDUAL'].includes(pair.pairType)
        ? 'Funding is not included in the NET pair. The overall Grid result is available in the grid card.'
        : 'Funding has not been allocated to the pair. The original position’s total NET is unconfirmed without its full closing-fill, fee and funding history. Pair profit is not added to remaining exchange UPL and alone does not prove the position has recovered.'}</Alert>
    </Stack>}</DialogContent><DialogActions><Button onClick={onClose}>Close</Button></DialogActions></Dialog>;
}

export function LifebuoySummary({ history, runId, symbol }) {
  const [open, setOpen] = useState(false);
  const rows = scopedPairs(history.rows, history.accountIds, { runId, symbol });
  const totals = pairTotals(rows);
  return <><Alert severity={history.errors.length || totals.unknown ? 'warning' : 'info'} sx={{ mt: 1.5 }}>
    Lifebuoy: {history.loading ? 'loading history' : `completed ${totals.completed}, in progress ${totals.pending}, require reconciliation ${totals.unknown}`}. Completed pair NET before funding: {pairMoney(totals.net, { status: totals.unknown ? 'UNKNOWN' : 'PENDING' })} USDT.
    {history.errors.length > 0 ? ' History unavailable or incomplete.' : ''} The result of the entire position is taken into account separately.
    <Button size="small" onClick={() => setOpen(true)}>All pairs and details</Button>
  </Alert><Dialog open={open} onClose={() => setOpen(false)} fullWidth maxWidth="lg"><DialogContent><LifebuoyReports history={history} filters={{ runId, symbol }} /></DialogContent><DialogActions><Button onClick={() => setOpen(false)}>Close</Button></DialogActions></Dialog></>;
}

export function LifebuoyReports({ history, filters = {}, title = 'Lifebuoy · pair history', compact = false }) {
  const [selected, setSelected] = useState(null);
  const rows = sortPairHistory(scopedPairs(history.rows, history.accountIds, { ...filters, includePendingOutsidePeriod: true }), { completedFirst: compact });
  const totals = pairTotals(rows);
  const activePair = selected ? rows.find((r) => r.accountId === selected.accountId && r.pairId === selected.pairId) : null;
  return <Card variant="outlined" sx={{ my: compact ? 0 : 2, ...(compact ? { border: 0 } : {}) }}><CardContent sx={compact ? { p: '0 !important' } : undefined}><Stack spacing={1.5}>
    {!compact && <Typography variant="h6">{title}</Typography>}
    <Typography>Completed: {totals.completed} · Running: {totals.pending} · Reconciliation required: {totals.unknown}. Completed pair NET before funding: <b>{pairMoney(totals.net, { status: totals.unknown ? 'UNKNOWN' : 'PENDING' })} USDT</b>.</Typography>
    {!compact && <Typography variant="caption">Only Lifebuoys for the selected accounts. Ordinary Grid BUY/SELL fills are counted separately. Active pairs are shown regardless of period; completed and stopped pairs use the selected period. The coin filter applies to all pairs. History is retained across new launches and sessions. Pair NET is not added to exchange PnL or completed Grid totals.</Typography>}
    <Typography variant="caption" color="text.secondary">{compact ? 'Completed pairs appear first. Pair NET uses that pair’s BUY and SELL fills; exchange closing PnL uses the average position price. These two results must not be added together.' : 'Planned and actual: quantity × price in USDT. Completed pairs appear below, highlighted in green.'}</Typography>
    {history.loading && <Typography>Loading pair history…</Typography>}
    {history.errors.map((message) => <Alert key={message} severity="warning">The pairs' history is incomplete: {message}. Only available verified results are shown.</Alert>)}
    <TableContainer sx={{ maxHeight: 420 }}><Table size="small" stickyHeader sx={compact ? { '& td, & th': { px: 1 } } : undefined}><TableHead><TableRow>{(compact ? ['Pair', 'Completion', 'Status', 'Buy', 'Sell', 'Fees', 'Pair NET, USDT', 'Exchange NET, USDT'] : ['Pair', 'Time', 'Status', 'BUY plan', 'Actual BUY', 'SELL Plan', 'Actual SELL', 'Pair Gross', 'Fees', 'Pair NET before funding', 'Exchange closing PnL']).map((text) => <TableCell key={text}>{text}</TableCell>)}</TableRow></TableHead><TableBody>
      {rows.map((row) => <TableRow key={`${row.accountId}:${row.pairId}`} hover onClick={() => setSelected(row)} sx={{ cursor: 'pointer', ...(!compact && row.status === 'COMPLETE' ? {
        backgroundColor: (theme) => alpha(theme.palette.success.main, 0.08),
        '&:hover': { backgroundColor: (theme) => alpha(theme.palette.success.main, 0.14) },
        '& > td:first-of-type': { borderLeft: '3px solid', borderLeftColor: 'success.main' },
      } : {}) }}>
        <TableCell><Button size="small" sx={{ whiteSpace: 'nowrap' }} title={row.pairId} onClick={() => setSelected(row)}>{row.symbol} · {pairReference(row)}</Button></TableCell>
        <TableCell>{time(row.closedAt)}{row.timeBasis !== 'NATIVE_EXECUTIONS' ? ' · activity log' : ''}</TableCell><TableCell>{pairStatusLabel(row.status, row)}</TableCell>
        {!compact && <PairTableLeg pair={row} side="Buy" planned />}<PairTableLeg pair={row} side="Buy" />
        {!compact && <PairTableLeg pair={row} side="Sell" planned />}<PairTableLeg pair={row} side="Sell" />
        {!compact && <TableCell>{pairMoney(row.pairGrossUsdt, row)}</TableCell>}<TableCell>{fees(row)}</TableCell><TableCell sx={{ fontWeight: 800 }}>{pairMoney(row.pairNetBeforeFundingUsdt, row)}</TableCell><TableCell>{pairMoney(row.nativeRealizedPnlUsdt, row)}</TableCell>
      </TableRow>)}
      {!rows.length && <TableRow><TableCell colSpan={11}>{history.loading ? 'Loading…' : history.errors.length ? 'No confirmed history' : history.rows.length ? 'There are no Lifebuoy pairs for the selected coin and period. Check out the filters above.' : '“Lifebuoy” has not yet launched on the selected accounts. If you launched pairs on another account, select it at the top of the page.'}</TableCell></TableRow>}
    </TableBody></Table></TableContainer>
    <Typography variant="caption">Funding and the original position's total result are unconfirmed in this report without the complete cash-flow ledger.</Typography>
  </Stack></CardContent><PairDetails pair={activePair} onClose={() => setSelected(null)} /></Card>;
}

export function LifebuoyTradeResult({ pair }) {
  const [open, setOpen] = useState(false);
  if (!pair) return '—';
  return <><Button size="small" onClick={() => setOpen(true)}>{['GRID_CELL','GRID_RESIDUAL'].includes(pair.pairType) ? (pair.pairType === 'GRID_RESIDUAL' ? 'Remaining Grid quantity' : 'Grid pair') : 'Lifebuoy'}: {pair.status === 'COMPLETE' ? pairMoney(pair.pairNetBeforeFundingUsdt, pair) : pairStatusLabel(pair.status, pair)}</Button><PairDetails pair={open ? pair : null} onClose={() => setOpen(false)} /></>;
}

export function LifebuoyOpenOrderLabel({ pair, side }) {
  const [open, setOpen] = useState(false);
  if (!pair) return null;
  return <><Stack spacing={0.5}>
    <Button size="small" variant="outlined" title={pair.pairId} sx={{ textTransform: 'none', alignSelf: 'flex-start', whiteSpace: 'nowrap' }} onClick={() => setOpen(true)}>
      Pair {pairReference(pair)} · {side === 'Buy' ? 'BUY' : 'SELL'}
    </Button>
    <Typography variant="caption" color="text.secondary">Lifebuoy</Typography>
    {side === 'Buy' && <Typography variant="body2">SELL Plan: {price(pair.requestedSellPrice)} USDT</Typography>}
  </Stack><PairDetails pair={open ? pair : null} onClose={() => setOpen(false)} /></>;
}

export function LifebuoyOrderMarker({ pair, side }) {
  const [open, setOpen] = useState(false);
  return <><Button size="small" variant="outlined" title="Details and cancellation of the pair" onClick={() => setOpen(true)}
    sx={{ px: .75, py: 0, minWidth: 0, textTransform: 'none', whiteSpace: 'nowrap' }}>Pair {pairReference(pair)}</Button>
    <Typography variant="caption" color="text.secondary" display="block">
      {side === 'Buy' ? `SELL Plan: ${price(pair.requestedSellPrice ?? pair.sellLimitPrice)}`
        : `Purchased: ${price(pair.buyPrice)}`}
    </Typography>
    <PairDetails pair={open ? pair : null} onClose={() => setOpen(false)} />
  </>;
}
