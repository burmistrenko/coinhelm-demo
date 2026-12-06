import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Accordion, AccordionDetails, AccordionSummary, Alert, Autocomplete, Box, Button,
  Checkbox, CircularProgress, InputAdornment, Stack, ToggleButton, ToggleButtonGroup, Table, TableBody, TableCell, TableContainer, TableHead, TableRow,
  TextField, Typography,
} from '@mui/material';
import AutoAwesomeOutlinedIcon from '@mui/icons-material/AutoAwesomeOutlined';
import ExpandMoreOutlinedIcon from '@mui/icons-material/ExpandMoreOutlined';
import { useAccount } from '../../../app/AccountContext';
import { createAccountApi } from '../../../api/client';
import { canUseTradingModules } from '../../exchange/exchangeCapabilities';
import { coinName, marketOptions, normalizeSymbol, sortMarketSymbols } from '../marketComparison';
import { reportGridTime } from '../../reports/analysisReports';
import MarketAnalysisDialog from './MarketAnalysisDialog';

// Keep the existing Market selection and limits as the initial news context.
const MAX_COINS = 12;
function groupedVolume(value) {
  const [whole, fraction] = value.split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  return fraction === undefined ? grouped : `${grouped}.${fraction}`;
}

function MarketAnalysisWorkspace({ account, kind }) {
  const isNews = kind === 'NEWS';
  const api = useMemo(() => createAccountApi(account.id), [account.id]);
  const [symbols, setSymbols] = useState(['BTCUSDT', 'ETHUSDT', 'SOLUSDT']);
  const [marketSuggestions, setMarketSuggestions] = useState([]);
  useEffect(() => {
    let active = true;
    api.getMarketWorkspace().then((result) => {
      if (!active) return;
      if (result.settings) setSymbols(result.settings.symbols);
      setMarketSuggestions(result.options || []);
    }).catch((failure) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [api]);
  const options = useMemo(() => sortMarketSymbols([...marketOptions, ...marketSuggestions, ...symbols]), [symbols, marketSuggestions]);
  const [history, setHistory] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [volatilityPeriod, setVolatilityPeriod] = useState('24h');
  const [universe, setUniverse] = useState('all');
  const [minAgeDays, setMinAgeDays] = useState('365');
  const [significantMoveThreshold, setSignificantMoveThreshold] = useState('0.5');
  const [lookAheadHours, setLookAheadHours] = useState('3');
  const [trendEfficiencyThreshold, setTrendEfficiencyThreshold] = useState('0.40');
  const movementValid = Number.isFinite(Number(significantMoveThreshold)) && Number(significantMoveThreshold) > 0
    && Number.isInteger(Number(lookAheadHours)) && Number(lookAheadHours) >= 1
    && trendEfficiencyThreshold.trim() !== '' && Number.isFinite(Number(trendEfficiencyThreshold))
    && Number(trendEfficiencyThreshold) >= 0 && Number(trendEfficiencyThreshold) <= 1;
  const [minQuoteVolume24h, setMinQuoteVolume24h] = useState('100000000');
  const thresholdsValid = minAgeDays.trim() !== '' && Number.isInteger(Number(minAgeDays)) && Number(minAgeDays) >= 0
    && minQuoteVolume24h.trim() !== '' && Number.isFinite(Number(minQuoteVolume24h)) && Number(minQuoteVolume24h) >= 0;
  const [selectedAnalysis, setSelectedAnalysis] = useState(null);
  const [refresh, setRefresh] = useState(0);
  const activeRef = useRef(false);
  useEffect(() => {
    activeRef.current = true;
    return () => { activeRef.current = false; };
  }, []);
  useEffect(() => {
    let active = true;
    setHistoryLoading(true);
    setError('');
    api.getMarketAnalysisHistory(50).then((response) => { if (active) setHistory((response.items || []).filter((item) => item.kind === kind)); })
      .catch((failure) => { if (active) setError(failure.message); })
      .finally(() => { if (active) setHistoryLoading(false); });
    if (isNews) api.getMarketAnalysisStatus().then((response) => { if (active) setStatus(response); })
      .catch((failure) => { if (active) setStatus({ available: false, reason: failure.message }); });
    return () => { active = false; };
  }, [api, refresh, kind, isNews]);
  const analyze = async () => {
    setBusy(isNews ? 'news' : 'volatility');
    setError('');
    try {
      const response = isNews
        ? await api.runMarketNewsAnalysis(symbols)
        : await api.runMarketVolatilityAnalysis(volatilityPeriod, {
            ...(universe === 'all' ? { universe } : { universe, minAgeDays: Number(minAgeDays), minQuoteVolume24h }),
            ...(volatilityPeriod === '30d' ? { significantMoveThreshold, lookAheadHours: Number(lookAheadHours), trendEfficiencyThreshold } : {}),
          });
      if (!activeRef.current) return;
      setHistory((current) => [response.item, ...current.filter((row) => row.id !== response.item.id)]);
      setSelectedAnalysis(response.item);
    } catch (failure) { if (activeRef.current) setError(failure.message); }
    finally { if (activeRef.current) setBusy(''); }
  };
  return <Stack spacing={2}>
    <Typography variant="body2" color="text.secondary">{isNews ? 'News for 24 hours, AI opinion and situation analysis for selected coins.' : `Mathematical rating ${account.exchange}`} {isNews ? `${account.title} · ${account.exchange}.` : ''}</Typography>
    {error ? <EventNotice severity="error" onClose={() => setError('')}>{error}</EventNotice> : null}
    {isNews && status && !status.available ? <Alert severity="warning">AI unavailable: {status.reason}</Alert> : null}
    {isNews ? <Stack direction={{ xs: 'column', md: 'row' }} spacing={1.5} alignItems={{ md: 'center' }}>
      {isNews ? <>
      <Autocomplete multiple freeSolo disableCloseOnSelect options={options} value={symbols}
        onChange={(_, values) => setSymbols(sortMarketSymbols(values.map(normalizeSymbol).filter(Boolean)).slice(0, MAX_COINS))}
        getOptionLabel={(symbol) => `${coinName(symbol)} / USDT`}
        getOptionDisabled={(symbol) => !symbols.includes(symbol) && symbols.length >= MAX_COINS}
        renderOption={(props, symbol, { selected }) => { const { key, ...rest } = props; return <li key={symbol} {...rest}><Checkbox checked={selected} sx={{ mr: 1 }} />{coinName(symbol)} / USDT</li>; }}
        renderInput={(params) => <TextField {...params} size="small" label="Coins for AI Analysis" placeholder="Select or enter ticker" />}
        limitTags={4} sx={{ flexGrow: 1, minWidth: 240 }} />
      <Button variant="contained" startIcon={busy ? <CircularProgress size={16} color="inherit" /> : <AutoAwesomeOutlinedIcon />} onClick={analyze} disabled={Boolean(busy) || !symbols.length || !status?.available}>AI News and Opinion</Button>
      </> : null}
    </Stack> : null}
    {!isNews ? <Box sx={{ p: { xs: 2, md: 2.5 }, border: '1px solid', borderColor: 'divider', borderRadius: 2, bgcolor: 'action.hover' }}>
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'minmax(0, 1fr) auto auto' }, gap: 2.5, alignItems: 'end' }}>
        <Stack spacing={.75} alignItems="flex-start">
          <Typography variant="caption" color="text.secondary">Coins</Typography>
          <ToggleButtonGroup exclusive size="small" value={universe} disabled={Boolean(busy)} onChange={(_, value) => value && setUniverse(value)} sx={{ flexWrap: 'wrap' }}>
            <ToggleButton value="all">All coins</ToggleButton>
            <ToggleButton value="age_liquidity" disabled={Boolean(busy) || account.exchange !== 'BINANCE'}>By age and liquidity</ToggleButton>
          </ToggleButtonGroup>
        </Stack>
        <Stack spacing={.75} alignItems="flex-start">
          <Typography variant="caption" color="text.secondary">Period</Typography>
          <ToggleButtonGroup exclusive size="small" value={volatilityPeriod} onChange={(_, value) => value && setVolatilityPeriod(value)} disabled={Boolean(busy)}>
            <ToggleButton value="24h">Per day</ToggleButton><ToggleButton value="30d">For a month</ToggleButton>
          </ToggleButtonGroup>
        </Stack>
        <Button variant="contained" onClick={analyze} disabled={Boolean(busy) || (universe !== 'all' && !thresholdsValid) || (volatilityPeriod === '30d' && !movementValid)} startIcon={busy ? <CircularProgress size={16} color="inherit" /> : null} sx={{ minHeight: 39, whiteSpace: 'nowrap' }}>Calculate top 30</Button>
      </Box>
      {universe !== 'all' ? <Box sx={{ mt: 3, pt: 2.5, borderTop: '1px solid', borderColor: 'divider' }}>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'minmax(0, 1fr) minmax(0, 1.4fr)' }, gap: 2, maxWidth: 580 }}>
          <TextField fullWidth size="small" type="number" label="Contract age from" value={minAgeDays} onChange={(event) => setMinAgeDays(event.target.value)} disabled={Boolean(busy)} inputProps={{ min: 0, step: 1 }} InputProps={{ endAdornment: <InputAdornment position="end">days</InputAdornment> }} />
          <TextField fullWidth size="small" label="Minimum 24h turnover" value={groupedVolume(minQuoteVolume24h)} onChange={(event) => setMinQuoteVolume24h(event.target.value.replace(/\s/g, '').replace(',', '.'))} disabled={Boolean(busy)} inputProps={{ inputMode: 'decimal' }} InputProps={{ endAdornment: <InputAdornment position="end">USDT</InputAdornment> }} />
        </Box>
        {!thresholdsValid ? <Alert severity="warning" sx={{ mt: 1.5 }}>Enter non-negative thresholds; age is an integer number of days.</Alert> : null}
      </Box> : null}
      {volatilityPeriod === '30d' ? <Box component="details" sx={{ mt: 2.5, pt: 2, borderTop: '1px solid', borderColor: 'divider' }}>
        <Box component="summary" sx={{ cursor: 'pointer', fontSize: 14 }}>Recovery and trend · 6h / 24h</Box>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 2, maxWidth: 580, mt: 2 }}>
          <TextField size="small" type="number" label="Minimum significant price movement, %" value={significantMoveThreshold} onChange={(event) => setSignificantMoveThreshold(event.target.value)} disabled={Boolean(busy)} inputProps={{ min: 0, step: 'any' }} />
          <TextField size="small" type="number" label="Price recovery window, hours" value={lookAheadHours} onChange={(event) => setLookAheadHours(event.target.value)} disabled={Boolean(busy)} inputProps={{ min: 1, step: 1 }} />
        </Box>
        <TextField size="small" type="number" label="Trend effectiveness threshold, 0–1" value={trendEfficiencyThreshold} onChange={(event) => setTrendEfficiencyThreshold(event.target.value)} disabled={Boolean(busy)} inputProps={{ min: 0, max: 1, step: 'any' }} sx={{ mt: 2, width: { xs: '100%', sm: 280 } }} />
        <Typography variant="caption" display="block" color="text.secondary" sx={{ mt: 1 }}>Reversion is the movement of at least one subsequent closing price in the opposite direction from the end of the initial movement. 0.5% and 3 hours are experimental initial settings.</Typography>
        {!movementValid ? <Alert severity="warning" sx={{ mt: 1 }}>The movement threshold must be positive, the window must be an integer from 1, and the trend threshold must be from 0 to 1.</Alert> : null}
      </Box> : null}
      {account.exchange !== 'BINANCE' ? <Typography variant="caption" display="block" color="text.secondary" sx={{ mt: 1.5 }}>The age and liquidity filter is currently only available for Binance.</Typography> : null}
      <Box component="details" sx={{ mt: 2, color: 'text.secondary', fontSize: 13 }}>
        <Box component="summary" sx={{ cursor: 'pointer', width: 'fit-content' }}>How it is calculated</Box>
        <Stack spacing={1} sx={{ mt: 1.25, maxWidth: 850 }}>
          <Typography variant="body2">{volatilityPeriod === '24h' ? 'Daily: absolute price change over 24 hours.' : 'Monthly: mean absolute hourly price change. The calculation uses up to 80 pairs with the highest daily turnover in the selected mode.'}</Typography>
          <Typography variant="body2">The filter takes into account active USDT perpetual contracts. Age - from the beginning of contract trading. 365 days and 100 million USDT - editable initial settings. If less than 30 coins match, all matching coins are shown. AI is not involved in the calculation.</Typography>
        </Stack>
      </Box>
    </Box> : null}
    {busy ? <Typography variant="body2" color="text.secondary">{isNews ? 'AI checks the news and prepares an opinion...' : 'We calculate volatility according to exchange data...'}</Typography> : null}
    <Box>
      <Stack direction="row" spacing={2} justifyContent="space-between" alignItems="center" sx={{ mb: 1.5 }}>
        <Box><Typography variant="h6" fontWeight={900}>{isNews ? 'History of AI News and Opinions' : 'History of volatility calculations'}</Typography>{isNews ? <Typography variant="body2" color="text.secondary">Saved reports of the current user.</Typography> : null}</Box>
        <Button variant="outlined" disabled={historyLoading || Boolean(busy)} onClick={() => setRefresh((value) => value + 1)}>Refresh</Button>
      </Stack>
      <TableContainer sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 1.5 }}>
        <Table size="small" aria-label={isNews ? 'History of AI News and Opinions' : 'History of volatility calculations'} sx={{ tableLayout: 'fixed', minWidth: 700 }}>
          <colgroup>{[12, 25, 43, 11, 9].map((width, index) => <col key={index} style={{ width: `${width}%` }} />)}</colgroup>
          <TableHead><TableRow><TableCell>Type</TableCell><TableCell>Request</TableCell><TableCell>Result</TableCell><TableCell>Date/time</TableCell><TableCell align="right">View</TableCell></TableRow></TableHead>
          <TableBody>{historyLoading ? <TableRow><TableCell colSpan={5}>Loading history…</TableCell></TableRow> : history.length ? history.map((item) => {
            const created = reportGridTime(item.createdAt);
            return <TableRow key={item.id} hover>
              <TableCell>{item.kind === 'NEWS' ? 'News' : 'Volatility'}</TableCell>
              <TableCell><Typography variant="body2" fontWeight={800}>{item.title}</Typography><Typography variant="caption" color="text.secondary">{item.period} · {item.exchange}{item.kind === 'VOLATILITY' ? ` · ${item.metadata?.universe === 'age_liquidity' ? 'By age and liquidity' : 'All coins'}` : ''}</Typography></TableCell>
              <TableCell><Typography variant="body2" color="text.secondary" noWrap>{isNews && item.content ? <span data-i18n-verbatim>{item.content}</span> : isNews ? 'No explanation' : `Calculation: ${item.symbols?.join(', ') || 'no data'}`}</Typography></TableCell>
              <TableCell sx={{ whiteSpace: 'nowrap' }}><Box>{created.date}</Box><Typography variant="caption" color="text.secondary">{created.time}</Typography></TableCell>
              <TableCell align="right"><Button size="small" variant="outlined" onClick={() => setSelectedAnalysis(item)}>Open</Button></TableCell>
            </TableRow>;
          }) : <TableRow><TableCell colSpan={5} sx={{ color: 'text.secondary' }}>{error ? 'Failed to load history. Try loading it again.' : 'The history will appear after the first analysis.'}</TableCell></TableRow>}</TableBody>
        </Table>
      </TableContainer>
    </Box>
    <MarketAnalysisDialog item={selectedAnalysis} open={Boolean(selectedAnalysis)} onClose={() => setSelectedAnalysis(null)} />
  </Stack>;
}

function MarketAnalysisSection({ kind, title }) {
  const { account, loading, error } = useAccount();
  const [expanded, setExpanded] = useState(false);
  return <Accordion expanded={expanded} onChange={(_, open) => setExpanded(open)} disableGutters elevation={0}
    sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 1, '&:before': { display: 'none' } }}>
    <AccordionSummary expandIcon={<ExpandMoreOutlinedIcon />} aria-controls={`market-analysis-content-${kind}`} id={`market-analysis-heading-${kind}`}>
      <Typography variant="h6" fontWeight={900}>{title}</Typography>
    </AccordionSummary>
    {expanded ? <AccordionDetails id={`market-analysis-content-${kind}`}>
      {loading ? <Typography>Loading accounts…</Typography> : error ? <EventNotice severity="warning">{error}</EventNotice>
        : account && canUseTradingModules(account) ? <MarketAnalysisWorkspace key={account.id} account={account} kind={kind} />
          : <Alert severity="info">Select a verified Bybit or Binance account from the top menu.</Alert>}
    </AccordionDetails> : null}
  </Accordion>;
}

export default function MarketAnalysisPanel() {
  return <Stack spacing={3}>
    <MarketAnalysisSection kind="NEWS" title="AI News and Opinion" />
    <MarketAnalysisSection kind="VOLATILITY" title="Volatility top 30" />
  </Stack>;
}
