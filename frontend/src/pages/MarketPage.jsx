import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert, Autocomplete, Box, Button, Card, CardContent, Checkbox, Chip, CircularProgress,
  Stack, Tab, Tabs,
  TextField, ToggleButton, ToggleButtonGroup, Tooltip, Typography,
} from '@mui/material';
import AddOutlinedIcon from '@mui/icons-material/AddOutlined';
import { createFilterOptions } from '@mui/material/Autocomplete';
import RefreshOutlinedIcon from '@mui/icons-material/RefreshOutlined';
import ShowChartOutlinedIcon from '@mui/icons-material/ShowChartOutlined';
import { useLocation } from 'react-router-dom';
import { useAccount } from '../app/AccountContext';
import MarketCandlestickChart from '../features/market/components/MarketCandlestickChart';
import MarketComparisonChart from '../features/market/components/MarketComparisonChart';
import { marketCandleFailure } from '../features/market/marketCandleFailure.js';
import { demoState } from '../api/demoMode';
import {
  chartCandles, coinName, compareCandles, marketColorsForSymbols, marketOptions, marketPeriods,
  marketFreshnessText, marketRefreshOutcome, mergeMarketSeries, normalizeSymbol, percentText, priceText,
  sortMarketSymbols,
} from '../features/market/marketComparison';

const MAX_COINS = 12;
const filterCoins = createFilterOptions();
// Serialize writes, including those finishing after leaving the page. A new
// mount waits for them before restoring the workspace.
let workspaceWrites = Promise.resolve();

export default function MarketPage() {
  const { api, accountId } = useAccount();
  const location = useLocation();
  return <MarketWorkspace key={accountId} api={api} navigation={location.pathname === '/market' ? location.state : null} />;
}

function MarketWorkspace({ api, navigation }) {
  const [workspace, setWorkspace] = useState(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setError('');
    workspaceWrites.then(() => api.getMarketWorkspace()).then((result) => {
      if (active) setWorkspace(result);
    }).catch((failure) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [api, attempt]);
  if (error) return <Alert severity="error" action={<Button onClick={() => setAttempt((value) => value + 1)}>Retry</Button>}>Failed to load market settings: {error}</Alert>;
  if (!workspace) return <Stack alignItems="center" spacing={1}><CircularProgress /><Typography>Loading market settings...</Typography></Stack>;
  return <MarketContent api={api} workspace={workspace} navigation={navigation} />;
}

function MarketContent({ api, workspace, navigation }) {
  const initial = workspace.settings || { symbols: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT'], period: '1h', chartView: 'comparison', candleSymbol: 'BTCUSDT' };
  const [symbols, setSymbols] = useState(() => {
    const requested = Array.from(new Set(
      (Array.isArray(navigation?.marketSymbols) ? navigation.marketSymbols : [])
        .map(normalizeSymbol).filter(Boolean),
    )).slice(0, MAX_COINS);
    return requested.length ? sortMarketSymbols(requested) : initial.symbols;
  });
  const [period, setPeriod] = useState(() => marketPeriods.some((item) => item.value === navigation?.marketPeriod) ? navigation.marketPeriod : initial.period);
  const [chartView, setChartView] = useState(initial.chartView);
  const [candleSymbol, setCandleSymbol] = useState(initial.candleSymbol);
  const [discovered, setDiscovered] = useState(workspace.options || []);
  const [selectionError, setSelectionError] = useState('');
  const [savingError, setSavingError] = useState('');
  const [checking, setChecking] = useState(false);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const [series, setSeries] = useState([]);
  const [errors, setErrors] = useState([]);
  const [loading, setLoading] = useState(true);
  const [updatedAt, setUpdatedAt] = useState(null);
  const [exchange, setExchange] = useState('');
  const requestId = useRef(0);
  const inFlight = useRef(null);
  const displayedKey = useRef(null);
  useEffect(() => {
    if (!navigation) return;
    const requested = [...new Set((navigation.marketSymbols || []).map(normalizeSymbol).filter(Boolean))].slice(0, MAX_COINS);
    if (requested.length) setSymbols(sortMarketSymbols(requested));
    if (marketPeriods.some(item => item.value === navigation.marketPeriod)) setPeriod(navigation.marketPeriod);
  }, [navigation]);
  const activePeriod = useMemo(() => marketPeriods.find((item) => item.value === period), [period]);
  const options = useMemo(() => sortMarketSymbols([...marketOptions, ...discovered, ...symbols]), [symbols, discovered]);

  const persist = useCallback((settings) => {
    // The read-only demo keeps the chosen coins and period in the page only.
    if (demoState().enabled) return;
    workspaceWrites = workspaceWrites.then(() => api.saveMarketWorkspace(settings)).then(() => {
      if (mounted.current) setSavingError('');
    }).catch((failure) => { if (mounted.current) setSavingError(failure.message); });
  }, [api]);
  const settings = useMemo(() => ({ symbols, period, chartView, candleSymbol: symbols.includes(candleSymbol) ? candleSymbol : (symbols[0] || '') }), [symbols, period, chartView, candleSymbol]);
  useEffect(() => { persist(settings); }, [persist, settings]);

  const chooseSymbols = async (values) => {
    const next = sortMarketSymbols(values.map((item) => normalizeSymbol(typeof item === 'string' ? item : item.inputSymbol)).filter(Boolean)).slice(0, MAX_COINS);
    setSelectionError('');
    setChecking(true);
    try {
      const missing = next.filter((symbol) => !options.includes(symbol));
      for (const symbol of missing) {
        const confirmed = await api.addMarketSymbol(symbol);
        if (!mounted.current) return;
        setDiscovered((current) => sortMarketSymbols([...current, confirmed.symbol]));
      }
      if (mounted.current) setSymbols(next);
    } catch (failure) { if (mounted.current) setSelectionError(failure.message); }
    finally { if (mounted.current) setChecking(false); }
  };

  const load = useCallback(async ({ quiet = false } = {}) => {
    const key = JSON.stringify([period, symbols]);
    if (inFlight.current === key) return;
    inFlight.current = key;
    const id = ++requestId.current;
    const preserve = quiet || displayedKey.current === key;
    if (!preserve) setLoading(true);
    const results = await Promise.allSettled(symbols.map((symbol) => api.getMarketCandles({
      symbol, interval: activePeriod.interval, limit: activePeriod.limit,
    })));
    if (id !== requestId.current) return;
    const colors = marketColorsForSymbols(symbols);
    const next = []; const failed = []; let source = '';
    results.forEach((result, index) => {
      const symbol = symbols[index];
      if (result.status !== 'fulfilled') { failed.push(marketCandleFailure(symbol, result.reason)); return; }
      const candles = activePeriod.visible ? result.value.candles.slice(-activePeriod.visible) : result.value.candles;
      const compared = compareCandles(candles);
      if (!compared) { failed.push(marketCandleFailure(symbol, null, true)); return; }
      source ||= result.value.exchange || 'BYBIT';
      next.push({
        symbol,
        color: colors.get(symbol),
        candles: chartCandles(candles),
        ...compared,
      });
    });
    const outcome = marketRefreshOutcome(next, source, preserve);
    if (outcome.apply) {
      setSeries(previous => preserve ? mergeMarketSeries(previous, outcome.series, symbols) : outcome.series);
      displayedKey.current = key;
      setExchange(outcome.exchange);
      setUpdatedAt(outcome.updatedAt);
    }
    inFlight.current = null;
    setErrors(failed); setLoading(false);
  }, [activePeriod, period, symbols, api]);

  useEffect(() => {
    if (!symbols.length) { ++requestId.current; setLoading(false); setSeries([]); setErrors([]); setUpdatedAt(null); return undefined; }
    load();
    const timer = window.setInterval(() => load({ quiet: true }), 60_000);
    return () => { ++requestId.current; inFlight.current = null; window.clearInterval(timer); };
  }, [load, symbols.length]);

  useEffect(() => {
    if (!symbols.includes(candleSymbol)) setCandleSymbol(symbols[0] || '');
  }, [candleSymbol, symbols]);

  const candleNote = `One candle: ${activePeriod.interval === 'D' ? '1 day' : `${activePeriod.interval} min`} · local time`;
  const selectedCandleSeries = series.find((item) => item.symbol === candleSymbol) || series[0];

  return <Stack spacing={2.5}>
    <Card><CardContent sx={{ p: { xs: 2, md: 3 }, '&:last-child': { pb: { xs: 2, md: 3 } } }}>
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0,1fr)', md: 'minmax(0,1fr) minmax(0,2fr) minmax(0,1fr)' }, alignItems: 'center', gap: 2 }}>
        <Stack direction="row" spacing={1} alignItems="center" sx={{ flexShrink: 0 }}><ShowChartOutlinedIcon color="primary" /><Typography variant="h5" fontWeight={900}>Market</Typography></Stack>
        <Autocomplete disabled={checking} loading={checking} size="small" multiple freeSolo forcePopupIcon disableCloseOnSelect options={options} value={symbols}
          filterOptions={(items, params) => {
            const filtered = filterCoins(items, params);
            const symbol = normalizeSymbol(params.inputValue);
            if (symbol && !items.includes(symbol) && !symbols.includes(symbol)) filtered.push({ inputSymbol: symbol });
            return filtered;
          }}
          onChange={(_, value) => chooseSymbols(value)}
          getOptionLabel={(item) => typeof item === 'string' ? `${coinName(item)} / USDT` : `Add ${coinName(item.inputSymbol)} / USDT`}
          getOptionDisabled={(item) => !symbols.includes(typeof item === 'string' ? item : item.inputSymbol) && symbols.length >= MAX_COINS}
          renderOption={(props, item, state) => {
            const { key, ...rest } = props;
            return typeof item === 'string'
              ? <li key={key || item} {...rest}><Checkbox checked={state.selected} sx={{ mr: 1 }} />{coinName(item)} / USDT</li>
              : <li key={item.inputSymbol} {...rest}><AddOutlinedIcon color="success" sx={{ mx: 1.25, mr: 2.25 }} /><Box><Typography variant="body2" fontWeight={700}>Add {coinName(item.inputSymbol)} / USDT</Typography><Typography variant="caption" color="text.secondary">Not on the list? Add your ticker</Typography></Box></li>;
          }}
          renderTags={(value, getTagProps) => value.map((symbol, index) => { const { key, ...tag } = getTagProps({ index }); return <Chip key={key || symbol} {...tag} size="small" label={coinName(symbol)} />; })}
          renderInput={(params) => <TextField {...params} label="Coins on the chart" placeholder="Find or add ticker" />}
          limitTags={4} sx={{ width: '100%', minWidth: 0, maxWidth: 650, justifySelf: 'center' }} />
        <Stack direction="row" spacing={1} alignItems="center" sx={{ justifySelf: { xs: 'start', md: 'end' } }}><Box sx={{ textAlign: 'right' }}><Typography variant="caption" color="text.secondary">{marketFreshnessText(updatedAt, loading)}</Typography></Box>
          <Tooltip title="Update quotes"><span><Button variant="outlined" startIcon={loading ? <CircularProgress size={15} /> : <RefreshOutlinedIcon />} disabled={loading || !symbols.length} onClick={() => load()}>{loading ? 'Updating' : 'Refresh'}</Button></span></Tooltip></Stack>
      </Box>
    </CardContent></Card>

    {savingError ? <Alert severity="error" action={<Button onClick={() => persist(settings)}>Retry</Button>}>Settings are not saved on the server: {savingError}</Alert> : null}
    {selectionError ? <Alert severity="warning">{selectionError}</Alert> : null}
    {!symbols.length ? <Alert severity="info">Select at least one coin.</Alert> : null}
    {errors.map((failure) => <Alert key={failure.symbol} severity={series.length ? 'warning' : 'error'}>
      <Typography variant="body2">{failure.message}</Typography>
      <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
        {failure.retryable ? <Button size="small" variant="outlined" disabled={loading} onClick={() => load()}>Retry download</Button> : null}
        <Button size="small" onClick={() => setSymbols((current) => current.filter((symbol) => symbol !== failure.symbol))}>Remove {coinName(failure.symbol)}</Button>
      </Stack>
    </Alert>)}

    <Card sx={{ bgcolor: 'rgba(8,18,34,.82)', overflow: 'hidden' }}><CardContent sx={{ p: { xs: 1.25, md: 2 }, '&:last-child': { pb: { xs: 1.25, md: 2 } } }}>
      <Stack direction={{ xs: 'column', md: 'row' }} spacing={1.5} alignItems={{ md: 'center' }} justifyContent="space-between" sx={{ px: 1, pb: 1.5, mb: 1.5, borderBottom: 1, borderColor: 'divider' }}>
      <Tabs value={chartView} onChange={(_, value) => setChartView(value)} sx={{ minWidth: 0, flexShrink: 0 }}>
        <Tab value="comparison" label="Price change" />
        <Tab value="candles" label="Candles" />
      </Tabs>
        <Stack spacing={0.5} sx={{ alignItems: { xs: 'flex-start', md: 'flex-end' } }}>
        
        <ToggleButtonGroup exclusive size="small" value={period} onChange={(_, value) => value && setPeriod(value)} sx={{ flexWrap: 'wrap' }}>
          {marketPeriods.map((item) => <ToggleButton key={item.value} value={item.value}>{item.label}</ToggleButton>)}
        </ToggleButtonGroup>
        
        </Stack>
      </Stack>
      {chartView === 'comparison' ? <>
        <Stack direction="row" spacing={1} useFlexGap sx={{ px: 1, pb: 1.5, overflowX: 'auto', flexWrap: 'nowrap' }}>{series.map((item) => <Box key={item.symbol} sx={{ minWidth: 170, flexShrink: 0, px: 1.25, py: .9, border: '1px solid', borderColor: 'divider', borderRadius: 1.5 }}><Stack direction="row" spacing={.75} alignItems="center"><Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: item.color }} /><Typography variant="caption" fontWeight={900}>{coinName(item.symbol)}</Typography><Typography variant="caption" fontWeight={800} color={item.changePct >= 0 ? 'success.main' : 'error.main'} sx={{ whiteSpace: 'nowrap' }}>{percentText(item.changePct)}</Typography></Stack><Typography fontWeight={800}>${priceText(item.lastPrice)}</Typography><Tooltip title="Largest decline from previous high based on closing candle prices"><Typography variant="caption" fontWeight={800} color="common.white">Max. drawdown: {percentText(item.maxDrawdownPct)}</Typography></Tooltip></Box>)}</Stack>
        {loading && !series.length ? <Stack minHeight={420} alignItems="center" justifyContent="center" spacing={1}><CircularProgress /><Typography color="text.secondary">Loading candles...</Typography></Stack>
          : series.length ? <MarketComparisonChart series={series} candleNote={candleNote} /> : <Box minHeight={360} display="grid" sx={{ placeItems: 'center' }}><Typography color="text.secondary">No data for graph</Typography></Box>}
      </> : <>
        {series.length ? <Tabs value={selectedCandleSeries?.symbol || false} onChange={(_, value) => setCandleSymbol(value)} variant="scrollable" scrollButtons="auto" sx={{ px: 1, minHeight: 38, '& .MuiTab-root': { minHeight: 38, py: .5 } }}>
          {series.map((item) => <Tab key={item.symbol} value={item.symbol} label={`${coinName(item.symbol)} / USDT`} />)}
        </Tabs> : null}
        {loading && !series.length ? <Stack minHeight={420} alignItems="center" justifyContent="center" spacing={1}><CircularProgress /><Typography color="text.secondary">Loading candles...</Typography></Stack>
          : selectedCandleSeries?.candles?.length ? <MarketCandlestickChart candles={selectedCandleSeries.candles} candleNote={candleNote} maxDrawdownPct={selectedCandleSeries.maxDrawdownPct} maxRisePct={selectedCandleSeries.maxRisePct} /> : <Box minHeight={360} display="grid" sx={{ placeItems: 'center' }}><Typography color="text.secondary">No data for candlestick chart</Typography></Box>}
      </>}
    </CardContent></Card>
    <Typography variant="caption" color="text.secondary">The graph is informational and does not influence Grid decisions. The last candle may not be closed yet.</Typography>

  </Stack>;
}
