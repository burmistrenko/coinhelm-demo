import FormControlLabel from '../../../components/ControlLabel';
import { EventNotice } from '../../../components/FloatingNotice';
import GridAutoMarginHealth from './GridAutoMarginHealth';
import GridAutoMarginRecovery from './GridAutoMarginRecovery';
import { autoMarginStatus } from '../gridAutoMarginStatus.js';
import { useEffect, useRef, useState } from 'react';
import { Accordion, AccordionSummary, AccordionDetails, Box, Chip, CircularProgress, Switch, Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Table, TableBody, TableCell, TableRow, TextField, Typography } from '@mui/material';
import { useAccount } from '../../../app/AccountContext';
import { useGridOperations } from './GridOperationsProvider';
import { lifebuoyCancelLabel, lifebuoyDefaults, lifebuoyFinal, lifebuoyFeedback, lifebuoyStatusLabel, lifebuoyShortStatus, lifebuoyPairGroups, validLifebuoyInput } from '../gridLifebuoy';
import { PairDetails, useLifebuoyHistory } from './LifebuoyReports';
import { extraBuyCashRows } from '../gridExtraBuy';

function noticeHidden(key) {
  try { return localStorage.getItem(key) === '1'; } catch { return false; }
}

const amount = (value) => value == null ? 'Unconfirmed' : Number(value).toLocaleString('en-US', { maximumFractionDigits: 8 });

export default function GridLifebuoyControl({ row, position, positionLoading, positionError, disabled, onDone, onAutoMargin, autoMarginBlockedReason = '', autoMarginRequest = null, open: openProp, onOpenChange, hideTrigger = false }) {
  const { api, accountId, account } = useAccount();
  // Demo only, advisory: same selected-account DEMO gate as the Extra BUY count feedback. While the
  // parent's existing `disabled` blocks Calculate / Start / New pair, the dialog shows the existing generic reason.
  // Buttons, handlers and their disabled props are unchanged; Live/unmarked/unknown/missing/mismatched: previous UI.
  const demoDisabledNotice = Boolean(account) && account.tradingMode === 'DEMO' && Boolean(accountId) && account.id === accountId && Boolean(disabled);
  // Demo only, advisory: reason from the parent's shared helper; '' on Live and for legacy
  // consumers. Ref updated during render so a stale switch handler re-checks the latest reason. The
  // parent handler and backend admission stay authoritative.
  const autoMarginReasonRef = useRef('');
  autoMarginReasonRef.current = autoMarginBlockedReason || '';
  // Demo only: unresolved original setting save of this coin (shared parent controller). Only
  // the auto-margin switch is blocked; the status and read-only check / explicit seal are shown once in the
  // dialog body (outside the normally collapsed explanatory section, so they are visible on reopen/reload).
  const autoMarginRequestRef = useRef(null);
  autoMarginRequestRef.current = autoMarginRequest;
  const autoMarginSubmitRef = useRef(false);
  const operations = useGridOperations();
  const [dismissedNotices, setDismissedNotices] = useState(() => new Set());
  const [innerOpen, setInnerOpen] = useState(false);
  const open = openProp ?? innerOpen;
  const setOpen = onOpenChange ?? setInnerOpen;
  const [form, setForm] = useState(() => lifebuoyDefaults(row));
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [selection, setSelection] = useState('LATEST');
  const [cancelConfirm, setCancelConfirm] = useState(false);
  const [completedPairId, setCompletedPairId] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const history = useLifebuoyHistory([accountId], row.status === 'POSITION_ONLY');
  const pairs = history.rows.filter((pair) => String(pair.runId) === String(row.run_id)
    && pair.symbol === row.symbol && String(pair.cycleGeneration) === String(row.cycle_generation));
  const { active: activePairs, completed: completedPairs } = lifebuoyPairGroups(pairs, result);
  const stoppedLaunches = pairs.filter(pair => pair.workflowStatus === 'STOPPED' && !pair.cancelRequested && !pair.buyOrderId);
  const latestStoppedLaunch = [...stoppedLaunches].sort((a, b) => Number(b.closedAt) - Number(a.closedAt))[0];
  const stoppedNoticeKey = latestStoppedLaunch
    ? `coinhelm:stopped-pair-notice:${accountId}:${row.run_id}:${row.cycle_generation}:${latestStoppedLaunch.pairId}` : null;
  const stoppedNoticeHidden = dismissedNotices.has(stoppedNoticeKey) || noticeHidden(stoppedNoticeKey);
  const dismissNotice = (key) => {
    if (!key) return;
    try { localStorage.setItem(key, '1'); } catch { /* Hide for this view if storage is unavailable. */ }
    setDismissedNotices((old) => new Set([...old, key]));
  };
  const feedback = lifebuoyFeedback(result);
  const feedbackNoticeKey = `coinhelm:pair-feedback:${accountId}:${row.run_id}:${row.symbol}:${row.cycle_generation}:${result?.sessionId ?? ''}:${error ? `error:${error}` : `${result?.status}:${result?.cancelRequested ?? false}:${feedback?.title}:${feedback?.message}`}`;
  const feedbackNoticeHidden = dismissedNotices.has(feedbackNoticeKey) || noticeHidden(feedbackNoticeKey);
  const selectedPair = pairs.find(pair => pair.pairId === result?.sessionId);
  const completedPair = pairs.find(pair => pair.pairId === completedPairId);
  const selectedId = selection === 'LATEST' ? activePairs[0]?.pairId : selection === 'NEW' ? null : selection;
  const newPair = selection === 'NEW' || (selection === 'LATEST' && !history.loading && !activePairs.length);
  const version = useRef(0);
  const alive = useRef(true);
  const scope = `${accountId}:${row.symbol}:${row.cycle_generation}`;
  const pending = result && result.status !== 'QUOTED' && !lifebuoyFinal(result.status);
  const quote = result?.quote;
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; version.current += 1; };
  }, []);
  useEffect(() => {
    version.current += 1; setOpen(false); setResult(null); setError(''); setBusy(false); setSelection('LATEST'); setCancelConfirm(false); setCompletedPairId(null);
    setForm(lifebuoyDefaults(row));
  }, [scope]);
  const current = (v) => alive.current && version.current === v;
  useEffect(() => {
    if (!open || !selectedId) return undefined;
    let cancelled = false;
    const v = version.current;
    setDetailLoading(true);
    api.getGridLifebuoy(selectedId).then((value) => { if (!cancelled && current(v)) setResult(value); })
      .catch((e) => { if (!cancelled && current(v)) setError(e.message); })
      .finally(() => { if (!cancelled && current(v)) setDetailLoading(false); });
    return () => { cancelled = true; };
  }, [open, scope, selectedId, api]);
  useEffect(() => {
    if ((!open && ['DONE', 'ABORTED'].includes(result?.buySubmissionStatus)) || !pending || busy) return undefined;
    let cancelled = false;
    let timer;
    const v = version.current;
    const refresh = async () => {
      try {
        const value = await api.getGridLifebuoy(result.sessionId);
        if (!cancelled && current(v)) { setResult(value); if (lifebuoyFinal(value.status)) onDone?.(); }
      } catch (e) { if (!cancelled && current(v)) setError(e.message); }
      if (!cancelled) timer = setTimeout(refresh, 2000);
    };
    timer = setTimeout(refresh, 2000);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [open, pending, busy, result?.sessionId, scope, api]);

  if (row.status !== 'POSITION_ONLY') return null;
  const edit = (name, value) => {
    version.current += 1;
    setForm((old) => ({ ...old, [name]: value }));
    setResult(null); setError('');
  };
  async function calculate() {
    const v = ++version.current;
    setBusy(true); setError(''); setResult(null);
    try {
      const value = await api.quoteGridLifebuoy({ ...form, symbol: row.symbol, cycleGeneration: row.cycle_generation });
      if (current(v)) setResult(value);
    } catch (e) { if (current(v)) setError(e.message); }
    finally { if (current(v)) setBusy(false); }
  }
  async function action(kind) {
    const v = ++version.current;
    const id = result.sessionId;
    setBusy(true); setError('');
    if (kind === 'apply') setResult((old) => ({ ...old, status: 'STARTING' }));
    try {
      const value = kind === 'apply'
        ? await operations.withMarginPending(accountId, row.symbol, () => api.applyGridLifebuoy(id))
        : await api.cancelGridLifebuoy(id);
      if (current(v)) { setResult(value); onDone?.(); }
    } catch (e) {
      if (current(v)) setError(`${e.message} Checking the same start request; resubmission is prohibited.`);
      try { const value = await api.getGridLifebuoy(id); if (current(v)) setResult(value); } catch { /* retain identity */ }
    } finally { if (current(v)) setBusy(false); }
  }
  const choose = (identity) => {
    if (busy) return;
    version.current += 1; setSelection(identity); setResult(null); setError(''); setDetailLoading(false);
    if (identity === 'NEW') setForm(lifebuoyDefaults(row));
  };
  const priceBuy = selectedPair?.buyPrice ?? quote?.prices?.[0];
  const priceSell = result?.sellPrice ?? selectedPair?.requestedSellPrice ?? quote?.stages?.at(-1)?.firstSell;
  return <>
    {hideTrigger ? null : <Button size="small" variant="outlined" disabled={busy || (disabled && !result && !row.lifebuoy_id)} onClick={() => setOpen(true)}>Lifebuoy</Button>}
    {(error || feedback) && !feedbackNoticeHidden && <EventNotice noticeKey={feedbackNoticeKey} severity={error ? 'error' : feedback.severity} onClose={() => dismissNotice(feedbackNoticeKey)} closeText="Hide notification" sx={{ width: '100%' }}>
      {error || <><Typography fontWeight={700}>Pair #{result.sessionId.slice(0, 8)} · {feedback.title}</Typography>{feedback.message}</>}
      <Button size="small" onClick={() => setOpen(true)}>More details</Button>
    </EventNotice>}
    {!error && !feedback && latestStoppedLaunch && !stoppedNoticeHidden && <EventNotice noticeKey={stoppedNoticeKey} severity="warning" onClose={() => dismissNotice(stoppedNoticeKey)} closeText="Hide notification" sx={{ width: '100%' }}>
      <Typography fontWeight={700}>Stopped start attempt for pair #{latestStoppedLaunch.pairId.slice(0, 8)} · BUY {amount(latestStoppedLaunch.requestedQuantity)} × {amount(latestStoppedLaunch.requestedBuyPrice)}</Typography>
      {latestStoppedLaunch.message}
      <Button size="small" onClick={() => { choose(latestStoppedLaunch.pairId); setOpen(true); }}>More details</Button>
    </EventNotice>}
    <Dialog open={open} onClose={() => { if (!busy) setOpen(false); }} fullWidth maxWidth="md">
      <DialogTitle>Lifebuoy · {row.symbol}</DialogTitle>
      <DialogContent dividers><Stack spacing={2.5}>
        {stoppedLaunches.map(pair => <Alert severity="warning" key={pair.pairId}>
          <Typography fontWeight={700}>Not started · pair #{pair.pairId.slice(0, 8)} · BUY {amount(pair.requestedQuantity)} × {amount(pair.requestedBuyPrice)}</Typography>
          {pair.message || 'The start attempt was stopped before BUY confirmation. A new calculation is required.'}
          <Button size="small" onClick={() => choose(pair.pairId)}>More details</Button>
        </Alert>)}
        <Stack direction="row" justifyContent="space-between" alignItems="center" spacing={1}>
          <Typography variant="subtitle1" fontWeight={800}>Running · {activePairs.length}</Typography>
          <Button variant={newPair ? 'contained' : 'outlined'} disabled={busy || disabled} onClick={() => choose('NEW')}>+ New pair</Button>
        </Stack>
        {history.loading ? <Typography color="text.secondary">Loading pairs...</Typography> : null}
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(2,minmax(0,1fr))' }, gap: 1 }}>
          {activePairs.map(pair => <Button key={pair.pairId} disabled={busy} variant="outlined" onClick={() => { if (selectedId !== pair.pairId) choose(pair.pairId); }}
            sx={{ textTransform: 'none', p: 1.5, textAlign: 'left', justifyContent: 'stretch', minWidth: 0,
              borderColor: selectedId === pair.pairId && !newPair ? 'primary.main' : 'divider',
              bgcolor: selectedId === pair.pairId && !newPair ? 'action.selected' : 'transparent' }}>
            <Stack spacing={1} sx={{ width: '100%', minWidth: 0 }}>
              <Stack direction="row" spacing={1} justifyContent="space-between" alignItems="center">
                <Typography variant="body2" fontWeight={800}>Pair #{pair.pairId.slice(0, 8)}</Typography>
                <Chip size="small" variant="outlined" color={pair.cancelRequested || pair.workflowStatus === 'BLOCKED' ? 'warning' : pair.workflowStatus === 'SELL_OPEN' ? 'success' : 'info'} label={lifebuoyShortStatus(pair)} />
              </Stack>
              <Typography variant="body2" color="text.primary">BUY {amount(pair.requestedBuyPrice ?? pair.buyLimitPrice)} → SELL {amount(pair.requestedSellPrice ?? pair.sellLimitPrice)}</Typography>
              <Typography variant="caption" color="text.secondary">Volume: {amount(pair.requestedQuantity)} {row.symbol.replace(/USDT$/, '')}</Typography>
            </Stack>
          </Button>)}
        </Box>
        {!history.loading && !activePairs.length ? <Typography color="text.secondary">No pairs are running. You can create a new one.</Typography> : null}
        {history.errors?.length > 0 && <Alert severity="warning">Failed to update the list of pairs: {history.errors.join('; ')}</Alert>}
        {completedPairs.length > 0 && <Accordion disableGutters elevation={0} sx={{ border: '1px solid', borderColor: 'divider', borderRadius: '8px !important', '&:before': { display: 'none' } }}>
          <AccordionSummary expandIcon={<Typography>⌄</Typography>}><Stack direction="row" alignItems="center" spacing={1}><Typography color="success.main" fontWeight={700}>Completed</Typography><Chip size="small" color="success" label={completedPairs.length} /></Stack></AccordionSummary>
          <AccordionDetails><Stack spacing={1}>{completedPairs.map(pair => <Box key={pair.pairId} sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 1, p: 1, bgcolor: 'action.hover', borderRadius: 1 }}>
            <Box><Typography variant="body2" fontWeight={700}>Pair #{pair.pairId.slice(0, 8)}</Typography><Typography variant="caption" color="text.secondary">BUY {amount(pair.buyPrice)} → SELL {amount(pair.sellPrice)}</Typography></Box>
            <Stack alignItems="flex-end"><Typography variant="body2" color="success.main">NET {pair.pairNetBeforeFundingUsdt == null ? '—' : `${Number(pair.pairNetBeforeFundingUsdt) > 0 ? '+' : ''}${amount(pair.pairNetBeforeFundingUsdt)}`} USDT</Typography><Button size="small" onClick={() => setCompletedPairId(pair.pairId)}>Details</Button></Stack>
          </Box>)}</Stack></AccordionDetails>
        </Accordion>}
        <Typography variant="caption" color="text.secondary">All pairs, including canceled ones, are saved in the report of this grid cycle.</Typography>
        <Stack direction="row" spacing={3}>
          {[['Market now', position?.markPrice], ['Average entry price', position?.avgPrice]].map(([label, value]) => <Box key={label}><Typography variant="caption" color="text.secondary">{label}</Typography><Typography fontWeight={800}>{positionLoading ? 'Refreshing…' : positionError || value == null || !Number.isFinite(Number(value)) || Number(value) <= 0 ? '—' : `${amount(value)} USDT`}</Typography></Box>)}
        </Stack>
        {detailLoading && <Stack direction="row" spacing={1} alignItems="center"><CircularProgress size={18} /><Typography color="text.secondary">Loading the selected pair...</Typography></Stack>}
        {pending && !detailLoading && <Box sx={{ p: 2, border: '1px solid', borderColor: 'divider', borderRadius: 2 }}>
          <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 2 }}><Typography fontWeight={800}>Pair #{result.sessionId.slice(0, 8)}</Typography><Chip size="small" color={result.status === 'BLOCKED' || result.cancelRequested ? 'warning' : 'info'} label={lifebuoyShortStatus({ workflowStatus: result.status, cancelRequested: result.cancelRequested })} /></Stack>
          <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 2 }}>
            <Box><Typography variant="caption" color="text.secondary">{selectedPair?.buyPrice != null ? 'Purchased' : 'BUY plan'}</Typography><Typography fontWeight={800}>{amount(selectedPair?.acquiredQuantity && Number(selectedPair.acquiredQuantity) > 0 ? selectedPair.acquiredQuantity : quote?.quantityPerBuy)} × {amount(priceBuy)}</Typography></Box>
            <Box><Typography variant="caption" color="text.secondary">{result.status === 'SELL_OPEN' ? 'Pending SELL' : 'SELL Plan'}</Typography><Typography fontWeight={800}>{amount(result.sellQuantity ?? quote?.quantityPerBuy)} × {amount(priceSell)}</Typography></Box>
          </Box>
          {result.status === 'BLOCKED' || result.cancelRequested || !['BUY_PENDING', 'SELL_OPEN'].includes(result.status) ? <Alert severity={result.status === 'BLOCKED' ? 'warning' : 'info'} sx={{ mt: 2 }}>{result.message || lifebuoyStatusLabel(result.status)}</Alert> : null}
        </Box>}
        {result && lifebuoyFinal(result.status) ? <Alert severity={result.status === 'DONE' ? 'success' : 'info'}>{result.status === 'DONE' ? 'The pair is complete. The result is saved in the Grid report.' : result.message || 'Launch stopped. The history is saved in the grid report.'}</Alert> : null}
        {newPair && !pending && !lifebuoyFinal(result?.status) && <Stack spacing={2}>
          <Typography variant="subtitle1" fontWeight={800}>New pair</Typography>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 2 }}>
            {[['buyPrice', 'BUY price, USDT'], ['sellPrice', 'SELL price, USDT'], ['quantity', `Quantity, ${row.symbol.replace(/USDT$/, '')}`], ['minimumNet', 'Minimum NET before funding, USDT'], ['maxCapitalUsdt', 'Additional capital limit, USDT']].map(([name, label]) => <TextField key={name} size="small" label={label} value={form[name]} type="number" disabled={busy} sx={name === 'maxCapitalUsdt' ? { gridColumn: '1 / -1' } : undefined} slotProps={{ htmlInput: { step: 'any' } }} onChange={(e) => edit(name, e.target.value)} />)}
          </Box>
          <FormControlLabel label="Use existing margin · maintain at least 3% distance to liquidation" control={<Switch checked={form.useExistingMargin} disabled={busy} onChange={event => edit('useExistingMargin', event.target.checked)} />} />
          <Typography variant="caption" color="text.secondary">Margin is not removed. If the distance to liquidation is insufficient, the calculation shows the required top-up. When disabled, the current distance percentage is preserved.</Typography>
          {Number(form.buyPrice) > 0 && Number(form.sellPrice) > 0 && Number(form.sellPrice) <= Number(form.buyPrice) ? <Alert severity="warning">The SELL price must be higher than the BUY price.</Alert> : null}
          <Alert severity="warning">A pair’s SELL may realize an exchange loss relative to the average position price. Pair profit does not guarantee that the whole position returns to profit.</Alert>
        </Stack>}
        {['NO_FUNDS', 'BLOCKED', 'UNCERTAIN'].includes(row.auto_margin_state?.status) && <Alert severity="warning">{row.auto_margin_state.message}</Alert>}
        {/* an unresolved original auto-margin setting save stays visible (status, read-only
            check, explicit seal) whenever the dialog is open, even with the explanatory section collapsed. */}
        {autoMarginRequest?.recovery ? <GridAutoMarginRecovery recovery={autoMarginRequest.recovery} onCheck={autoMarginRequest.check} onSeal={autoMarginRequest.seal} /> : null}
        {demoDisabledNotice ? <Alert severity="info">Wait until the current operation completes and the data is updated</Alert> : null}
        {error && <Alert severity="error">{error}</Alert>}
        {result?.status === 'QUOTED' && quote && <Stack spacing={1.5}>
          <Alert severity="info">BUY {quote.quantityPerBuy} at {quote.prices.join(' · ')} → SELL {quote.stages.at(-1)?.firstSell}. Prices do not move automatically.</Alert>
          <Table size="small"><TableBody>{[
            ['Position margin has already been taken into account, USDT', quote.marginBalance], ['Additional margin required, USDT', quote.marginUsdt], ['BUY reserve, USDT', quote.buyReserveUsdt],
            ['Fee reserve, USDT', quote.feeReserveUsdt], ['Total additional capital, USDT', quote.totalUsdt],
            ...extraBuyCashRows(quote, 'Available now, USDT'), ['Balance, USDT', quote.remainingUsdt],
            ['Target distance to liquidation, %', quote.targetDistancePct], ['Estimated distance to liquidation after BUY, %', quote.stages.at(-1)?.distancePct], ['Current liquidation price', quote.currentLiquidation], ['Liquidation price after BUY at the lower Mark Price', quote.stages.at(-1)?.liquidation],
          ].map(([label, value]) => <TableRow key={label}><TableCell>{label}</TableCell><TableCell align="right">{amount(value)}</TableCell></TableRow>)}</TableBody></Table>
          <Typography variant="caption">{quote.lifebuoy?.useExistingMargin ? 'The estimated minimum distance to liquidation after BUY is 3%, using existing collateral.' : 'Preserves the current distance-to-liquidation percentage when the Mark Price reaches the BUY price.'} Calculated using the exchange's risk tiers, with reserves for fees and rounding; future funding and price falls below BUY are not covered. Initial margin is not removed.</Typography>

          {!quote.affordable && <Alert severity="warning">There are not enough available funds or the capital limit has been exceeded. Change parameters and recalculate.</Alert>}
        </Stack>}
        <Accordion disableGutters elevation={0} sx={{ borderTop: '1px solid', borderColor: 'divider', '&:before': { display: 'none' } }}>
          <AccordionSummary expandIcon={<Typography>⌄</Typography>}><Typography variant="body2" color="text.secondary">How it works and safeguards</Typography></AccordionSummary>
          <AccordionDetails><Stack spacing={1.5}>
            <Typography variant="body2">Each pair is a separate BUY → SELL. The calculation includes other pending buys. The ordinary grid remains stopped and the position retains TP/SL. Pair prices do not change automatically.</Typography>
            <FormControlLabel label="Auto margin top-up · below 3% → double the distance to liquidation" control={<Switch checked={autoMarginStatus(row).enabled} disabled={busy || disabled || Boolean(autoMarginBlockedReason) || Boolean(autoMarginRequest?.blocked)} onChange={async event => {
              // One immediate submit guard (ref) besides the disabled state; latest reason/original re-checked.
              if (busy || disabled || autoMarginReasonRef.current || autoMarginRequestRef.current?.blocked || autoMarginSubmitRef.current) return;
              // Demo: the shared per-coin controller owns this setting request (blocked state,
              // explained outcome notice in the original view only). The dialog busy/error belong to the pair
              // operations: never acquired, cleared or overwritten here, so Close and the rest stay available.
              const managed = Boolean(autoMarginRequestRef.current);
              autoMarginSubmitRef.current = true;
              if (!managed) { setBusy(true); setError(''); }
              let ok;
              try { ok = await onAutoMargin?.(row, event.target.checked); } catch { ok = undefined; } finally { autoMarginSubmitRef.current = false; }
              if (managed || !alive.current) return; // Demo: no local state; legacy: no state update after unmount
              if (ok === false) setError('Failed to change auto top up. Update your data and check your protection status.');
              setBusy(false);
            }} />} />
            {autoMarginBlockedReason ? <Alert severity="info">{autoMarginBlockedReason}</Alert> : null}
            <Typography variant="caption" color="text.secondary">The setting is saved immediately and continues to apply to the whole position after the pair finishes. When the distance to liquidation is below 3%, the target is to double that distance. These margin top-ups are outside the pair's capital limit; insufficient funds and exchange delays can prevent protection from working.</Typography>
            <GridAutoMarginHealth row={row} />
            <Typography variant="caption" color="text.secondary">Pair NET is based on the pair's own BUY and is not added to the exchange PnL of its SELL. Funding and total position NET require a complete history.</Typography>
          </Stack></AccordionDetails>
        </Accordion>
      </Stack></DialogContent>
      <DialogActions sx={{ px: 3, py: 2, display: 'block' }}>
        <Stack spacing={1.5}>
          <Stack direction="row" justifyContent="flex-end" spacing={1}>
        <Button disabled={busy} onClick={() => setOpen(false)}>Close</Button>
        {result && result.status !== 'QUOTED' && result.buySubmissionStatus !== 'ABORTED' && !lifebuoyFinal(result.status) && <Button color="warning" disabled={busy || detailLoading || result.cancelRequested} onClick={() => setCancelConfirm(true)}>{result.cancelRequested ? 'Canceling · awaiting exchange confirmation' : lifebuoyCancelLabel(result.status)}</Button>}
        {newPair && !pending && !lifebuoyFinal(result?.status) && <Button variant={result?.status === 'QUOTED' ? 'outlined' : 'contained'} disabled={busy || disabled || !validLifebuoyInput(form)} onClick={calculate}>{busy ? 'Calculating…' : 'Calculate'}</Button>}
        {result?.status === 'QUOTED' && <Button variant="contained" disabled={busy || disabled || !quote?.affordable} onClick={() => action('apply')}>Start pair</Button>}
          </Stack>
        </Stack>
      </DialogActions>
    </Dialog>
    <PairDetails pair={completedPair || null} onClose={() => setCompletedPairId(null)} />
    <Dialog open={cancelConfirm} onClose={() => { if (!busy) setCancelConfirm(false); }}>
      <DialogTitle>{lifebuoyCancelLabel(result?.status)} · {row.symbol}?</DialogTitle>
      <DialogContent>Cancel only the remaining orders of the selected pair. Purchased coins and added margin remain in the position under its overall TP/SL. Other pairs are unchanged. No market close or new buy is submitted.</DialogContent>
      <DialogActions><Button disabled={busy} onClick={() => setCancelConfirm(false)}>Back</Button><Button color="warning" disabled={busy} onClick={() => { setCancelConfirm(false); action('cancel'); }}>{lifebuoyCancelLabel(result?.status)}</Button></DialogActions>
    </Dialog>
  </>;
}
