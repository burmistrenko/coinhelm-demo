import GridEntryQuote from '../features/grid/components/GridEntryQuote';
import ExchangeFeeFields from '../features/exchange/components/ExchangeFeeFields';
import { localizedNumberFormat } from '../i18n/format';
import FormControlLabel from '../components/ControlLabel';
import { markPriceRelation, positionPriceColor } from '../features/positions/positionPriceFacts';
import { notifyCoinStarted } from '../features/liquidation/liquidationReminder';
import PartialPositionClose from '../features/positions/components/PartialPositionClose';
import { calculatorEntryPlan } from '../features/calculator/calculatorEntryManagement';
import { startVisiblePolling, settledDisplayValues } from '../app/visiblePolling';
import CalculatorActiveTrades from '../features/calculator/components/CalculatorActiveTrades';
import CalculatorProtectionEditor from '../features/calculator/components/CalculatorProtectionEditor';
import CalculatorMarginEditor from '../features/calculator/components/CalculatorMarginEditor';
import CompletedProcessReport from '../features/reports/components/CompletedProcessReport';
import { useEffect, useMemo, useState } from 'react';
import {
  Alert, Autocomplete, Box, Button, Card, CardContent, CircularProgress, Divider,
  Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, Grid, InputLabel, MenuItem, Select, Stack, TextField, Typography,
} from '@mui/material';
import CalculateOutlinedIcon from '@mui/icons-material/CalculateOutlined';
import SendOutlinedIcon from '@mui/icons-material/SendOutlined';
import { useAccount } from '../app/AccountContext';
import ConfirmationDialog from '../components/ConfirmationDialog';
import CalculatorCloseConfirmation from '../features/calculator/components/CalculatorCloseConfirmation';
import FloatingNotice from '../components/FloatingNotice';
import ModuleAccountGate from '../components/ModuleAccountGate';
import { averageAbsoluteCandleMove, calculatorMarketSnapshot } from '../features/calculator/calculatorMarketDisplay';
import {
  estimateMarketExecution, fundingMeaning, humanTradeSummary, liveOrderPreview, rangePositionPct,
} from '../features/calculator/calculatorDecision';
import { readCalculatorForm, storeCalculatorForm } from '../features/calculator/calculatorFormState';
import { calculatorEntryNotice, calculatorSubmissionPresentation } from '../features/calculator/calculatorSubmissionState';
import { coinName, marketOptions, percentText, priceText } from '../features/market/marketComparison';

const compact = localizedNumberFormat({ maximumFractionDigits: 2, notation: 'compact' });

function display(value, suffix = '', digits = 8) {
  if (value == null || value === '') return '—';
  const parsed = Number(value);
  return Number.isFinite(parsed)
    ? `${new Intl.NumberFormat('en-US', { maximumFractionDigits: digits }).format(parsed)}${suffix}`
    : '—';
}

function signedDisplay(value, suffix = '', digits = 3) {
  if (value == null || value === '') return '—';
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return '—';
  return `${parsed > 0 ? '+' : ''}${display(parsed, suffix, digits)}`;
}

function closeBreakdown(position) {
  return [
    ['Result by order book before fees', signedDisplay(position.grossUsdt, ' USDT')],
    [`Entry fee · ${position.entryFeeRole || 'at the fee rate'} estimate`, display(position.estimatedEntryFeeUsdt, ' USDT', 3)],
    ['Exit fee · taker estimate', display(position.estimatedExitFeeUsdt, ' USDT', 3)],
  ];
}

function Metric({ label, value, tone, note }) {
  return <Card variant="outlined" sx={{ height: '100%' }}><CardContent><Typography variant="body2" color="text.secondary">{label}</Typography><Typography variant="h5" color={tone} sx={{ mt: .75 }}>{value}</Typography>{note ? <Typography variant="caption" color="text.secondary">{note}</Typography> : null}</CardContent></Card>;
}

function Fact({ label, value, tone, note }) {
  return <Box><Typography variant="caption" color="text.secondary">{label}</Typography><Typography fontWeight={900} color={tone}>{value}</Typography>{note ? <Typography variant="caption" color="text.secondary" display="block">{note}</Typography> : null}</Box>;
}

function MarketMove({ label, value }) {
  const tone = value == null || value === 0 ? 'text.primary' : value > 0 ? 'success.main' : 'error.main';
  return <Fact label={label} value={value == null ? '—' : percentText(value)} tone={tone} />;
}

function until(timestamp) {
  const difference = Number(timestamp) - Date.now();
  if (!Number.isFinite(difference) || difference <= 0) return 'Now';
  const totalMinutes = Math.ceil(difference / 60_000);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return hours ? `${hours} h ${minutes} min` : `${minutes} min`;
}

function CalculatorWorkspace({ accountId }) {
  const { api, account } = useAccount();
  const exchangeName = account?.exchange === 'BINANCE' ? 'Binance' : 'Bybit';
  const tradingMode = account?.tradingMode === 'LIVE' ? 'LIVE' : 'Demo';
  const isDemo = account?.tradingMode === 'DEMO';
  const [form, setForm] = useState(() => {
    return readCalculatorForm(window.localStorage, accountId, marketOptions);
  });
  const [refreshVersion,setRefreshVersion]=useState(0);
  const [quote, setQuote] = useState(null);
  const [orderOpen, setOrderOpen] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [requestId, setRequestId] = useState('');
  const [placedOrder, setPlacedOrder] = useState(null);
  const [placedNoticeOpen, setPlacedNoticeOpen] = useState(false);
  const [market, setMarket] = useState(null);
  const [context, setContext] = useState(null);
  const [marketBusy, setMarketBusy] = useState(true);
  const [marketError, setMarketError] = useState('');
  const [managedPosition, setManagedPosition] = useState(null);
  const [closeBusy, setCloseBusy] = useState(false);
  const [closeCommandId, setCloseCommandId] = useState(null);
  const [closeNotice, setCloseNotice] = useState(null);
  const [confirmation, setConfirmation] = useState(null);
  const set = (key, value) => {
    setForm((current) => ({ ...current, [key]: value }));
    setQuote(null); setRequestId(''); setPlacedOrder(null); setPlacedNoticeOpen(false); setError('');
  };
  const payload = () => ({
    ...form,
    entryPrice: form.orderKind === 'LIMIT' ? Number(form.entryPrice) : null,
    takeProfitPct: Number(form.takeProfitPct), stopLossPct: Number(form.stopLossPct),
    marginUsdt: Number(form.marginUsdt), leverage: Number(form.leverage),
    fundingHours: Number(form.fundingHours),
    demoMakerFeePct: !isDemo || form.demoMakerFeePct === '' ? null : Number(form.demoMakerFeePct),
    demoTakerFeePct: !isDemo || form.demoTakerFeePct === '' ? null : Number(form.demoTakerFeePct),
  });
  const calculate = async () => {
    setBusy('calculate'); setError('');
    try {
      const result = await api.calculateTrade(payload());
      setQuote(result); setRequestId(window.crypto.randomUUID()); setPlacedOrder(null); setPlacedNoticeOpen(false);
    } catch (requestError) { setError(requestError.message); }
    finally { setBusy(''); }
  };
  const submitPlace = async () => {
    if (!quote || !requestId || quote.blockers.length || context?.conflict?.neutralActive) return;
    setBusy('place'); setError('');
    try {
      const placed = (await api.placeCalculatedTrade(requestId, payload())).order;
      setPlacedOrder(placed);
      setConfirmation(null);
      setOrderOpen(false);
      notifyCoinStarted(accountId, form.symbol, placed?.id || placed?.orderId || requestId);
      setPlacedNoticeOpen(true);
    }
    catch (requestError) { setError(requestError.message); }
    finally { setBusy(''); }
  };
  const requestPlace = () => {
    if (!quote || !requestId || quote.blockers.length || context?.conflict?.neutralActive) return;
    setConfirmation({
      type: 'PLACE',
      title: `Confirm entry · ${form.symbol}`,
      description: form.orderKind === 'MARKET'
        ? `${form.direction} Market entry will be sent to ${tradingMode} now. The actual price may differ from the calculated ${display(quote.facts.entryPrice, ' USDT')}; entry fee - taker.`
        : `A ${form.direction} Limit PostOnly entry order for ${tradingMode} will be placed at ${form.entryPrice} USDT.`,
      details: [
        `Account: ${account?.title} · ${exchangeName} · ${tradingMode}.`,
        `Quantity: ${display(quote.economics.quantity)} · notional: ${display(quote.economics.notional, ' USDT')}.`,
        `Take Profit: ${display(quote.facts.takeProfitPrice, ' USDT')} · PostOnly maker after actual execution.`,
        ...(quote.facts.stopLossEnabled === false
          ? ['No Stop Loss: there is no automatic exit to limit losses. Loss at SL and the reward-to-risk ratio have not been calculated.']
          : [`Stop Loss: ${display(quote.facts.stopLossPrice, ' USDT')} · Market taker.`,
            `Estimated loss at SL: ${display(quote.economics.plannedLossAtStopLoss, ' USDT')}.`]),
      ],
      confirmLabel: form.orderKind === 'MARKET' ? 'Enter the market now' : 'Place entry order',
      confirmColor: 'success',
    });
  };
  const submitClosePosition = async (orderId) => {
    if (!orderId || closeBusy) return;
    setCloseBusy(true); setCloseNotice(null); setError('');
    try {
      const result = await api.closeCalculatorPosition(orderId);
      setCloseCommandId(result.commandId);
      setCloseNotice({ severity: 'info', text: result.message || 'Close command accepted.' });
    } catch (requestError) {
      setError(requestError.message); setCloseBusy(false);
    }
  };
  const requestClosePosition = () => {
    if (!managedPosition || closeBusy) return;
    setConfirmation({ type: 'CLOSE', position: managedPosition });
  };
  const closeDetails = (position) => [
    `Position size: ${display(position.quantity)}.`,
    `Estimated exit price: ${display(position.exitVwap, ' USDT')}.`,
    ...closeBreakdown(position).map(([label, value]) => `${label}: ${value}.`),
    `Calculated total after fees: ${signedDisplay(position.estimatedNetUsdt, ' USDT')}.`,
    'The actual price and outcome will be determined after execution on the exchange.',
  ];
  const confirmAction = () => {
    const type = confirmation?.type;
    if (type === 'PLACE') submitPlace();
  };
  const complete = form.symbol && form.takeProfitPct && form.stopLossPct && form.marginUsdt && form.leverage
    && (form.orderKind === 'MARKET' || form.entryPrice);
  const economics = quote?.economics;
  const withoutStopLoss = form.stopLossPct !== '' && Number(form.stopLossPct) === 0;
  const preview = useMemo(() => liveOrderPreview(form, context), [form, context]);
  const quoteExecution = useMemo(() => (
    quote?.inputs?.orderKind === 'MARKET'
      ? estimateMarketExecution(quote.orderbook, quote.inputs.direction, quote.economics.quantity)
      : null
  ), [quote]);
  const rangePosition = rangePositionPct(
    context?.market?.lastPrice, context?.market?.lowPrice24h, context?.market?.highPrice24h,
  );
  const spreadPct = context?.market?.ask1Price && context?.market?.bid1Price
    ? (Number(context.market.ask1Price) / Number(context.market.bid1Price) - 1) * 100
    : null;
  const conflictBlocked = context?.conflict?.blocked === true;
  const recoveredSubmission = context?.submission?.symbol === form.symbol ? context.submission : null;
  const submissionPresentation = calculatorSubmissionPresentation(recoveredSubmission);
  const conflictStatus = marketError ? 'Coin availability has not been confirmed' : !context
    ? 'Checking…'
    : conflictBlocked ? context.conflict.reasons.join('. ') : 'Yes, no conflicts found';

  useEffect(() => { storeCalculatorForm(window.localStorage, accountId, form); }, [accountId, form]);

  useEffect(() => {
    if (!form.symbol) {
      setMarket(null); setContext(null); setManagedPosition(null); setMarketError(''); setMarketBusy(false);
      return undefined;
    }
    let active = true;
    const load = async () => {
      if (!market) setMarketBusy(true);
      try {
        const [minutes, hours, fourHours] = settledDisplayValues(await Promise.allSettled([
          api.getMarketCandles({ symbol: form.symbol, interval: '1', limit: 241 }),
          api.getMarketCandles({ symbol: form.symbol, interval: '60', limit: 25 }),
          api.getMarketCandles({ symbol: form.symbol, interval: '240', limit: 43 }),
        ]));
        if (!active || document.visibilityState === 'hidden') return;
        const snapshot = calculatorMarketSnapshot(minutes.candles, hours.candles);
        if (!snapshot) throw new Error('The exchange did not return the current price');
        setMarket({ ...snapshot, typicalFourHoursPct: averageAbsoluteCandleMove(fourHours.candles),
          loadedAt: Number(minutes.observedAt) || Date.now() });
        const result = await api.getCalculatorSnapshot(form.symbol);
        if (!active) return;
        setContext(result.context); setManagedPosition(result.position); setMarketError('');
      } catch (requestError) {
        if (active) setMarketError(requestError.message);
        throw requestError;
      } finally { if (active) setMarketBusy(false); }
    };
    setMarket(null); setContext(null); setManagedPosition(null); setMarketError(''); setMarketBusy(true);
    const stop = startVisiblePolling(load);
    return () => { active = false; stop(); };
  }, [form.symbol, refreshVersion]);

  useEffect(() => {
    if (!closeCommandId) return undefined;
    let active = true;
    let timer;
    const poll = async () => {
      try {
        const command = await api.getCalculatorCommand(closeCommandId);
        if (!active) return;
        if (command.status === 'ERROR') {
          setError(command.error || 'Failed to close position.');
          setCloseBusy(false); setCloseCommandId(null);
          return;
        }
        if (command.status === 'DONE') {
          try {
            const fresh = await api.getCalculatorCloseQuote(form.symbol);
            if (!active) return;
            setManagedPosition(fresh);
          } catch (quoteError) {
            if (!active) return;
            if (quoteError.status === 404) {
              setManagedPosition(null);
              setContext(await api.getCalculatorContext(form.symbol));
              setCloseNotice({ severity: 'success', text: 'The position is completely closed. Exchange data has been updated.' });
              setCloseBusy(false); setCloseCommandId(null);
              return;
            }
            throw quoteError;
          }
        }
        timer = window.setTimeout(poll, 1200);
      } catch (requestError) {
        if (!active) return;
        setCloseNotice({ severity: 'warning', text: `Closing is in progress, but status check is temporarily unavailable: ${requestError.message}` });
        timer = window.setTimeout(poll, 2500);
      }
    };
    timer = window.setTimeout(poll, 500);
    return () => { active = false; window.clearTimeout(timer); };
  }, [closeCommandId, form.symbol]);

  const marketOverview = <Card variant="outlined"><CardContent>
      <Stack direction={{ xs: 'column', md: 'row' }} spacing={2.5} alignItems={{ md: 'center' }}>
        <Box sx={{ minWidth: 210 }}><Typography variant="body2" color="text.secondary">Current price · {coinName(form.symbol)} / USDT</Typography><Stack direction="row" spacing={1} alignItems="center"><Typography variant="h4" fontWeight={900}>{market ? priceText(market.price) : '—'}</Typography>{marketBusy ? <CircularProgress size={18} /> : null}</Stack><Typography variant="caption" color="text.secondary">{exchangeName} · {market?.loadedAt ? `updated ${new Date(market.loadedAt).toLocaleTimeString('en-US')}` : 'loading'} · auto update</Typography></Box>
        <Box><Fact label="Mark Price" value={display(context?.market?.markPrice, ' USDT')} note="market benchmark for PnL" /></Box>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2,1fr)', sm: 'repeat(4,1fr)' }, gap: { xs: 1.5, md: 3 }, flexGrow: 1 }}>
          <MarketMove label="1 minute" value={market?.changes.minute} />
          <MarketMove label="5 minutes" value={market?.changes.fiveMinutes} />
          <MarketMove label="4 hours" value={market?.changes.fourHours} />
          <MarketMove label="24 hours" value={market?.changes.day} />
        </Box>
      </Stack>
      <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1.5 }}>The change measures the move from the opening price of the candle nearest the start of each period to the current price.</Typography>
      {marketError ? <Alert severity="warning" sx={{ mt: 2 }}>{marketError}</Alert> : null}
    </CardContent></Card>;

  return <Stack spacing={2.5}>
    <Typography variant="h5" fontWeight={900}>Trade calculator</Typography>
    <Card><CardContent>
      <Autocomplete options={marketOptions} value={form.symbol || null}
        disabled={Boolean(busy) || closeBusy}
        onChange={(_event, value) => { set('symbol', value || ''); setOrderOpen(false); }}
        getOptionLabel={(symbol) => `${coinName(symbol)} / USDT`}
        renderInput={(params) => <TextField {...params} label="Select a coin" />} />
    </CardContent></Card>
    {form.symbol ? <>
    <Typography variant="body2" color="text.secondary">Review the market, then open the position form, calculate the plan and confirm entry.</Typography>
    <CalculatorActiveTrades selectedSymbol={form.symbol} onSelect={(symbol) => set('symbol', symbol)}
      onChanged={()=>setRefreshVersion(v=>v+1)} onPrepare={row=>{
        setForm(current=>({...current,...calculatorEntryPlan(row.inputs)}));setQuote(null);setRequestId('');setPlacedOrder(null);setPlacedNoticeOpen(false);setContext(null);setOrderOpen(true);setRefreshVersion(v=>v+1);
      }} />
    <FloatingNotice
      notice={error
        ? { severity: 'error', text: error }
        : closeNotice
          ? closeNotice
          : placedOrder && placedNoticeOpen
            ? calculatorEntryNotice(placedOrder, recoveredSubmission, quote?.account || account) : null}
      onClose={() => { if (error) setError(''); else if (closeNotice) setCloseNotice(null); else setPlacedNoticeOpen(false); }}
    />
    <Alert severity="info">Green or red price movement is a context, not a command to buy or sell. The numbers below help you see the risk, but the decision is yours.</Alert>
    <Alert severity="warning">Trading account: {account?.title} · {exchangeName} · {tradingMode}. Choose Limit PostOnly or Market for entry. Take Profit is reduce-only PostOnly after the entry fills. Stop Loss uses Market when enabled. SL 0 means no Stop Loss. Maker TP may wait for a fill.</Alert>

    {account?.tradingMode === 'LIVE' && (context?.account?.liveTradingEnabled ?? account?.liveTradingEnabled) !== true ? <Alert severity="warning">LIVE trading is disabled. Enable permission for this account in the Keys and Connections section.</Alert> : null}

    {submissionPresentation ? <Alert severity={submissionPresentation.severity}>
      <Typography fontWeight={900}>{submissionPresentation.title}</Typography>
      <Typography variant="body2">{submissionPresentation.message}</Typography>
      <Typography variant="body2" sx={{ mt: 1 }}>
        {recoveredSubmission.symbol} {recoveredSubmission.direction} · status {recoveredSubmission.status}
        {recoveredSubmission.exchangeOrderId ? ` · order ${recoveredSubmission.exchangeOrderId}` : ''}
      </Typography>
      <Typography variant="caption" display="block">Request: {recoveredSubmission.requestId} · updated {recoveredSubmission.updatedAt ? new Date(recoveredSubmission.updatedAt).toLocaleString('en-US') : '—'}</Typography>
      {recoveredSubmission.error ? <Typography variant="body2" sx={{ mt: 1 }}>Reason: {recoveredSubmission.error}</Typography> : null}
    </Alert> : null}

    {managedPosition ? <Card sx={{ borderLeft: '4px solid', borderColor: 'warning.main' }}><CardContent>
      <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} alignItems={{ md: 'center' }}>
        <Box flexGrow={1}>
          <Typography variant="h6" fontWeight={900}>Active Calculator position · {managedPosition.symbol}</Typography>
          <Typography variant="body2" color="text.secondary">{managedPosition.direction} · current estimate for a full reduce-only Market close as of {new Date(Number(managedPosition.observedAtMs)).toLocaleTimeString('en-US')}</Typography>
        </Box>
        <Stack direction="row" spacing={1} alignItems="center">
          <CalculatorMarginEditor key={`margin-${managedPosition.orderId}`} api={api} position={managedPosition}
            disabled={closeBusy || managedPosition.status !== 'ACTIVE'} onChanged={setManagedPosition} />
          <CalculatorProtectionEditor key={managedPosition.orderId} api={api} position={managedPosition}
            disabled={closeBusy || managedPosition.status !== 'ACTIVE'} onChanged={setManagedPosition} />
          {/* Demo-only remount when the managed Calculator position owner changes. */}
          <PartialPositionClose key={isDemo ? JSON.stringify(['calculator', managedPosition.orderId == null ? null : String(managedPosition.orderId)]) : undefined}
            symbol={managedPosition.symbol} disabled={closeBusy || managedPosition.status !== 'ACTIVE'} onDone={() => api.getCalculatorCloseQuote(managedPosition.symbol).then(setManagedPosition).catch(() => {})} />
          <Button color="error" variant="contained" disabled={closeBusy} onClick={requestClosePosition}>
            {closeBusy ? 'Closing...' : 'Close now'}
          </Button>
        </Stack>
      </Stack>
      <Grid container spacing={2} sx={{ mt: .5 }}>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Size" value={display(managedPosition.quantity)} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Average position price" value={display(managedPosition.averagePrice, ' USDT')} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Mark Price" value={display(managedPosition.markPrice, ' USDT')} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Mark relative to the position price" value={markPriceRelation(managedPosition.averagePrice, managedPosition.markPrice)} tone={positionPriceColor(managedPosition.averagePrice, managedPosition.markPrice, managedPosition.direction)} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Estimated exit price (VWAP)" value={display(managedPosition.exitVwap, ' USDT')} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Unrealized PnL by Mark" value={signedDisplay(managedPosition.unrealisedPnlUsdt, ' USDT')} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Calculated total after fees" value={signedDisplay(managedPosition.estimatedNetUsdt, ' USDT')} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Take Profit" value={display(managedPosition.takeProfit, ' USDT')} note="Limit · maker" /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Stop Loss" value={Number(managedPosition.stopLoss) === 0 ? 'Not set' : display(managedPosition.stopLoss, ' USDT')} note="Market · taker" /></Grid>
      </Grid>
      <Divider sx={{ my: 1.5 }} />
      <Grid container spacing={2}>
        {closeBreakdown(managedPosition).map(([label, value]) => <Grid key={label} size={{ xs: 6, md: 3 }}>
          <Fact label={label} value={value} />
        </Grid>)}
      </Grid>
      <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1.5 }}>
        The order book estimate includes both entry and exit fees. Funding and price changes after the snapshot are excluded. Fee rate source: {managedPosition.feeSource}.
      </Typography>
    </CardContent></Card> : null}

    {marketOverview}

    <Card><CardContent><Typography variant="h6" fontWeight={900} sx={{ mb: 2 }}>What's happening in the market now</Typography>
      <Grid container spacing={2.5}>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Mark Price" value={display(context?.market?.markPrice, ' USDT')} note="market benchmark for PnL" /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Bid / Ask" value={`${display(context?.market?.bid1Price)} / ${display(context?.market?.ask1Price)}`} note={`spread ${display(spreadPct, '%', 4)}`} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="24h low / high" value={`${display(context?.market?.lowPrice24h)} / ${display(context?.market?.highPrice24h)}`} note={rangePosition == null ? '—' : `price at ${display(rangePosition, '%', 1)} of the range`} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Typical 4h movement" value={display(market?.typicalFourHoursPct, '%', 3)} note="average |open → close| in 7 days" /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="24h turnover" value={context?.market?.turnover24h ? `${compact.format(Number(context.market.turnover24h))} USDT` : '—'} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="24h volume" value={context?.market?.volume24h ? compact.format(Number(context.market.volume24h)) : '—'} note={coinName(form.symbol)} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Open Interest" value={context?.market?.openInterestValue ? `${compact.format(Number(context.market.openInterestValue))} USDT` : display(context?.openInterest?.value)} note={`5m change: ${signedDisplay(context?.openInterest?.change5mPct, '%')}`} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Funding" value={signedDisplay(Number(context?.market?.fundingRate) * 100, '%', 4)} note={`${fundingMeaning(form.direction, context?.market?.fundingRate)} · via ${until(context?.market?.nextFundingTime)}`} /></Grid>
      </Grid>
      <Alert severity="info" sx={{ mt: 2 }}>CoinHelm does not calculate the liquidation price before opening a position and does not use a fictitious liquidation level as an admission condition. The Mark Price above is only a market guideline for PnL.</Alert>
    </CardContent></Card>

    <Button variant="contained" color="success" startIcon={<SendOutlinedIcon />} onClick={() => setOrderOpen(true)}>Open position</Button>
    <Dialog open={orderOpen} onClose={() => !busy && setOrderOpen(false)} fullWidth maxWidth="lg">
      <DialogTitle>New position · {coinName(form.symbol)} / USDT</DialogTitle>
      <DialogContent dividers><Stack spacing={2.5}>
        <Typography variant="body2" color="text.secondary">Parameters → calculation → entry confirmation</Typography>
        {marketOverview}
        {error ? <Alert severity="error">{error}</Alert> : null}
    <Card><CardContent>
      <Stack direction="row" spacing={1} alignItems="center">
        <Typography variant="h6" fontWeight={900}>Order plan</Typography>
        <Box
          component="span"
          role="img"
          aria-label={!context ? 'Status is being checked' : conflictBlocked ? 'The coin cannot be used' : 'The coin can be used'}
          sx={{
            width: 13,
            height: 13,
            flexShrink: 0,
            borderRadius: '50%',
            bgcolor: !context ? 'text.disabled' : conflictBlocked ? 'error.main' : 'success.main',
            boxShadow: !context ? 'none' : conflictBlocked ? '0 0 0 3px rgba(211, 47, 47, 0.16)' : '0 0 0 3px rgba(46, 125, 50, 0.16)',
          }}
        />
      </Stack>
      <Typography variant="body2" color="text.secondary" sx={{ mt: .5, mb: 2 }}>{conflictStatus}</Typography>
      <Grid container spacing={2}>
      <Grid size={{ xs: 12, md: 3 }}><FormControl fullWidth><InputLabel>Side</InputLabel><Select label="Side" value={form.direction} onChange={(event) => set('direction', event.target.value)}><MenuItem value="LONG">LONG - buy</MenuItem><MenuItem value="SHORT">SHORT - sale</MenuItem></Select></FormControl></Grid>
      <Grid size={{ xs: 12, md: 3 }}><FormControl fullWidth><InputLabel>Entry type</InputLabel><Select label="Entry type" value={form.orderKind} onChange={(event) => set('orderKind', event.target.value)}><MenuItem value="LIMIT">Limit PostOnly · maker</MenuItem><MenuItem value="MARKET">Market · enter now · taker</MenuItem></Select></FormControl></Grid>
      <Grid size={{ xs: 12, md: 3 }}><TextField fullWidth type="number" label={form.orderKind === 'MARKET' ? 'Estimated Market price' : 'Entry price'} value={form.orderKind === 'MARKET' ? (form.direction === 'LONG' ? context?.market?.ask1Price : context?.market?.bid1Price) || '' : form.entryPrice} disabled={form.orderKind === 'MARKET'} onChange={(event) => set('entryPrice', event.target.value)} helperText={form.orderKind === 'MARKET' ? 'Actual price may vary · taker fee' : 'USDT · rests in the order book; an order that would fill immediately is canceled'} /><Box sx={{ mt: 1 }}><GridEntryQuote symbol={form.symbol} enabled={orderOpen} /></Box></Grid>
      <Grid size={{ xs: 12, md: 3 }}><TextField fullWidth type="number" label="Take Profit, % from entry" value={form.takeProfitPct} onChange={(event) => set('takeProfitPct', event.target.value)} helperText="From the actual average price of the position" /></Grid>
      <Grid size={{ xs: 12, md: 3 }}><TextField fullWidth type="number" label="Stop Loss, % from entry" value={form.stopLossPct} onChange={(event) => set('stopLossPct', event.target.value)} helperText="0 — without Stop Loss; positive value - % of actual average price" /><FormControlLabel control={<Checkbox checked={withoutStopLoss} onChange={(event) => set('stopLossPct', event.target.checked ? '0' : '')} />} label="Without Stop Loss" /></Grid>
      <Grid size={{ xs: 12, md: 2 }}><TextField fullWidth type="number" label="Margin, USDT" value={form.marginUsdt} onChange={(event) => set('marginUsdt', event.target.value)} /></Grid>
      <Grid size={{ xs: 12, md: 2 }}><TextField fullWidth type="number" label="Leverage" value={form.leverage} onChange={(event) => set('leverage', event.target.value)} /></Grid>
      <Grid size={{ xs: 12, md: 2 }}><TextField fullWidth type="number" label="Funding, hours" value={form.fundingHours} onChange={(event) => set('fundingHours', event.target.value)} /></Grid>
      <Grid size={{ xs: 12 }}><ExchangeFeeFields symbols={[form.symbol]} /></Grid>
    </Grid>
      <Divider sx={{ my: 2.5 }} />
      <Typography variant="h6" sx={{ mb: 1.5 }}>Preliminary - until exact calculation</Typography>
      <Grid container spacing={2.5}>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Indicative entry price" value={display(preview.reference, ' USDT')} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Planned notional" value={display(preview.notional, ' USDT', 2)} note="margin × leverage, before rounding" /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Take Profit" value={display(preview.takeProfitDistancePct, '%', 3)} note={`price reference ${display(preview.takeProfitPrice, ' USDT')}`} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Stop Loss" value={withoutStopLoss ? 'Not set' : display(preview.stopLossDistancePct, '%', 3)} note={withoutStopLoss ? 'there is no automatic exit for losses' : `price reference ${display(preview.stopLossPrice, ' USDT')}`} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Entry" value={form.orderKind === 'MARKET' ? 'Market · taker' : 'PostOnly · maker'} note={form.orderKind === 'MARKET' ? 'at available order book prices' : 'does not take liquidity'} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Exits" value={withoutStopLoss ? 'TP maker · without SL' : 'TP maker · SL taker'} note={withoutStopLoss ? 'Take Profit only' : 'TP — maker fee; SL — market exit'} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Available after reserves" value={context?.account?.availableBalance != null && preview.notional != null && Number(form.marginUsdt) > 0 ? display(Number(context?.account?.availableBalance) - Number(form.marginUsdt), ' USDT', 2) : '—'} note="no fees or funding yet" /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><Fact label="Who pays the funding" value={fundingMeaning(form.direction, context?.market?.fundingRate)} /></Grid>
      </Grid>
      {context?.account?.availableBalanceMessage ? <Alert severity="warning" sx={{ mt: 2 }}>{context.account.availableBalanceMessage}</Alert> : null}
      <Alert severity="info" sx={{ mt: 2 }}>These TP/SL prices are preliminary and use the entered entry price. After each actual fill, CoinHelm recalculates the levels from the exchange position’s average entry price using your percentages and rounds them to the exchange tick size.</Alert>
      <Button sx={{ mt: 2 }} variant="contained" startIcon={<CalculateOutlinedIcon />} disabled={Boolean(busy) || !complete || !context || context.conflict?.blocked || submissionPresentation?.blocking} onClick={calculate}>{busy === 'calculate' ? 'Calculating…' : 'Calculate'}</Button>
    </CardContent></Card>

    {quote ? <>
      <Card sx={{ borderLeft: '4px solid', borderColor: quote.blockers.length ? 'error.main' : 'primary.main' }}><CardContent><Typography variant="h6" fontWeight={900} sx={{ mb: 1.5 }}>What does this calculation mean?</Typography><Stack spacing={1}>{humanTradeSummary(quote, market?.typicalFourHoursPct).map((line) => <Typography key={line}>• {line}</Typography>)}</Stack></CardContent></Card>
      <Grid container spacing={2}>
        <Grid size={{ xs: 12, md: 3 }}><Metric label="After Take Profit" value={display(economics.netAtTakeProfit, ' USDT', 2)} tone={Number(economics.netAtTakeProfit) > 0 ? 'success.main' : 'error.main'} note={`to TP ${display(economics.takeProfitDistancePct, '%', 3)}`} /></Grid>
        <Grid size={{ xs: 12, md: 3 }}><Metric label="Loss at Stop Loss" value={display(economics.plannedLossAtStopLoss, ' USDT', 2)} tone="error.main" note={quote.facts.stopLossEnabled === false ? 'SL not set · risk not limited by stop' : `${display(economics.riskPctOfEquity, '%', 3)} of USDT Equity`} /></Grid>
        <Grid size={{ xs: 12, md: 3 }}><Metric label="Reward-to-risk ratio" value={display(economics.riskReward, '', 3)} note="after expenses are taken into account" /></Grid>
        <Grid size={{ xs: 12, md: 3 }}><Metric label="Break-even price" value={display(economics.breakEvenPrice, ' USDT')} note="fees + funding reserve" /></Grid>
      </Grid>
      {quote.blockers.map((message) => <Alert severity="error" key={message}>{message}</Alert>)}
      {quote.warnings.map((message) => <Alert severity="warning" key={message}>{message}</Alert>)}
      <Card><CardContent><Typography variant="h6" fontWeight={900} sx={{ mb: 2 }}>Exact Scenario</Typography><Grid container spacing={2}>
        {[
          ['Entry price', display(quote.facts.entryPrice)], ['TP based on planned entry', display(quote.facts.takeProfitPrice, ' USDT')], ['SL based on planned entry', quote.facts.stopLossEnabled === false ? 'Not set' : display(quote.facts.stopLossPrice, ' USDT')], ['Quantity', display(economics.quantity)], ['Notional', display(economics.notional, ' USDT')], ['Actual margin', display(economics.margin, ' USDT')],
          ['Capital reserve', display(economics.capitalReserved, ' USDT')], ['Reserve/Equity', display(economics.reservedPctOfEquity, '%', 3)], ['Available after order', display(economics.availableAfterOrder, ' USDT', 2)], ['Distance to Stop Loss', display(economics.stopLossDistancePct, '%', 3)],
          ['Entry fee', display(economics.entryFee, ' USDT')], ['TP fee', display(economics.takeProfitFee, ' USDT')], ['SL fee', display(economics.stopLossFee, ' USDT')], ['Funding expense', `${display(economics.fundingCost, ' USDT')} · ${economics.fundingEvents} events`],
          ['All expenses at TP', display(economics.totalCostAtTakeProfit, ' USDT')], ['All expenses at SL', display(economics.totalCostAtStopLoss, ' USDT')], ['VWAP for current order book', quoteExecution ? display(quoteExecution.vwap, ' USDT') : 'Not applicable for Limit'], ['Estimated slippage', quoteExecution ? display(quoteExecution.slippagePct, '%', 4) : 'Not applicable for Limit'],
        ].map(([label, value]) => <Grid key={label} size={{ xs: 12, sm: 6, md: 3 }}><Fact label={label} value={value} /></Grid>)}
      </Grid><Alert severity="info" sx={{ mt: 2 }}>Liquidation price was not calculated or used to admit this exact scenario.</Alert><Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 2 }}>Maker: {display(Number(quote.facts.makerFeeRate) * 100, '%')} · taker: {display(Number(quote.facts.takerFeeRate) * 100, '%')} · source: {quote.facts.feeSource} · funding rate: {display(Number(quote.facts.fundingRate) * 100, '%')} · qty step: {quote.facts.qtyStep} · tick: {quote.facts.tickSize}. Calculation: {quote.facts.entryFeeRole}-entry, maker Take Profit, {quote.facts.stopLossEnabled === false ? 'without Stop Loss' : 'taker Stop Loss'}. Displayed TP/SL prices use the planned entry; after a fill they are recalculated from the actual avgPrice. Possible funding income is not added to profit.</Typography></CardContent></Card>
      <Button color="success" variant="contained" startIcon={<SendOutlinedIcon />} disabled={Boolean(busy) || Boolean(placedOrder) || context?.conflict?.neutralActive || quote.blockers.length > 0 || quote.account?.liveTradingEnabled !== true} onClick={requestPlace}>{busy === 'place' ? 'Submitting…' : placedOrder ? 'Entry submitted' : form.orderKind === 'MARKET' ? `Enter the market now · ${tradingMode}` : `Place PostOnly entry · ${tradingMode}`}</Button>
    </> : null}
      </Stack></DialogContent>
      <DialogActions><Button disabled={Boolean(busy)} onClick={() => setOrderOpen(false)}>Close</Button></DialogActions>
    </Dialog>
    </> : null}
    <CompletedProcessReport api={api} account={account} calculatorOnly />
    {confirmation?.type === 'CLOSE' ? <CalculatorCloseConfirmation
      key={confirmation.position.orderId} api={api} position={confirmation.position}
      details={closeDetails} onChanged={setManagedPosition}
      onCancel={() => setConfirmation(null)}
      onConfirm={(orderId) => { setConfirmation(null); submitClosePosition(orderId); }} /> : null}
    <ConfirmationDialog
      open={confirmation?.type === 'PLACE'}
      title={confirmation?.title || ''}
      description={confirmation?.description || ''}
      details={confirmation?.details || []}
      confirmLabel={confirmation?.confirmLabel}
      confirmColor={confirmation?.confirmColor}
      onCancel={() => setConfirmation(null)}
      busy={busy === 'place'}
      actionError={error}
      onConfirm={confirmAction}
    />
  </Stack>;
}

export default function CalculatorPage() {
  return <ModuleAccountGate module="CALCULATOR">{(account) => <CalculatorWorkspace key={account.id} accountId={account.id} />}</ModuleAccountGate>;
}
