import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import {
  Accordion, AccordionDetails, AccordionSummary, Alert, Autocomplete, Box, Button,
  Card, CardContent, CircularProgress, Dialog, DialogActions, DialogContent,
  DialogTitle, MenuItem, Stack, Table, TableBody, TableCell, TableContainer,
  TableHead, TableRow, TextField, Typography,
} from '@mui/material';
import CalculateOutlinedIcon from '@mui/icons-material/CalculateOutlined';
import ExpandMoreOutlinedIcon from '@mui/icons-material/ExpandMoreOutlined';
import SaveOutlinedIcon from '@mui/icons-material/SaveOutlined';
import { useAccount } from '../../../app/AccountContext';

const number = (value, digits = 3) => value == null ? '—' : Number(value).toLocaleString('en-US', { maximumFractionDigits: digits });
const date = value => value ? new Date(value).toLocaleString('en-US') : '—';

function StudyResult({ result }) {
  const market = result.market;
  const plan = result.plan;
  return <Stack spacing={1.5} sx={{ mt: 2 }}>
    <Typography variant="h6" fontWeight={900}>{result.symbol} · {result.exchange} {result.tradingMode}</Typography>
    <Typography variant="body2" color="text.secondary">Market: {date(market.fromMs)} — {date(market.toMs)}. Closed candles only, {market.candleIntervalMinutes} min.</Typography>
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', sm: 'repeat(3,1fr)' }, gap: 1.5 }}>
      {[
        ['Range width based on market data', `${number(market.targetWidthPct)}%`],
        ['Daily volatility', `${number(market.realizedDailyLogVolatilityPct)}%`],
        ['Drawdown based on candle closes', `${number(market.maxCloseDrawdownPct)}%`],
        [`Maximum rise over ${market.movementHours}h`, `${number(market.maxUpwardExcursionPct)}%`],
        [`Maximum drop over ${market.movementHours}h`, `${number(market.maxDownwardExcursionPct)}%`],
        ['Historical windows covered', `${number(market.empiricalCoveragePct, 1)}% of ${market.historicalWindows}`],
      ].map(([label, value]) => <Box key={label}><Typography variant="caption" color="text.secondary">{label}</Typography><Typography fontWeight={800}>{value}</Typography></Box>)}
    </Box>
    <Typography variant="body2">Width covers {market.coveragePercentile}% of observed maximum deviations for {market.movementHours}h in both directions from the beginning of the historical window.</Typography>
    {plan ? <Card variant="outlined"><CardContent>
      <Typography fontWeight={900} sx={{ mb: 1 }}>Grid with acceptable economics</Typography>
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(2,1fr)', gap: 1.5 }}>
        {[
          ['Width after rounding', `${number(plan.rangePct)}%`], ['Cells', plan.gridCount],
          ['Minimum step', `${number(plan.stepPct, 4)}%`], ['Lowest cell NET', `${number(plan.worstCell.netUsdt, 4)} USDT`],
          ['Cell notional', `${number(plan.orderNotionalUsdt, 2)} USDT`],
          ['Margin/leverage', `${number(result.inputs.marginUsdt, 2)} USDT / ${result.inputs.leverage}×`],
          ['Lower limit', number(plan.lowerPrice, 8)], ['Upper limit', number(plan.upperPrice, 8)],
        ].map(([label, value]) => <Box key={label}><Typography variant="caption" color="text.secondary">{label}</Typography><Typography fontWeight={800}>{value}</Typography></Box>)}
      </Box>
    </CardContent></Card> : <Alert severity="warning">{result.blockers.join(' ')}</Alert>}
    <Typography variant="caption" color="text.secondary">Maker {number(Number(result.fees.makerFeeRate) * 100, 4)}% · Taker {number(Number(result.fees.takerFeeRate) * 100, 4)}% · {result.fees.source}. Calculated {date(result.calculatedAt)}.</Typography>
    <Alert severity="info">{result.warnings.join(' ')}</Alert>
    <Typography variant="body2" color="text.secondary">This calculates the range and trading economics; it is not a profit forecast. Market drawdown differs from the drawdown of a leveraged position. Before starting, run a fresh Calculator check and review your TP/SL.</Typography>
  </Stack>;
}

export default function GridMarketStudyPanel({ draft, options, running, disabled, onApply, marketAction, heading }) {
  const { api } = useAccount();
  const [open, setOpen] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const [inputs, setInputs] = useState(null);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [history, setHistory] = useState([]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const loadHistory = async (requestedPage = 1) => {
    setHistoryLoading(true); setHistoryError('');
    try {
      const response = await api.getGridMarketStudies(requestedPage);
      if (!alive.current) return;
      setHistory(response.items); setHasMore(response.hasMore); setPage(requestedPage);
    } catch (failure) { if (alive.current) setHistoryError(failure.message); }
    finally { if (alive.current) setHistoryLoading(false); }
  };
  const start = () => {
    const selected = draft.symbols.find(row => row.enabled);
    setInputs({ symbol: selected?.symbol || '', minimumNetUsdt: draft.minNetProfitUsdt,
      leverage: draft.leverage, marginUsdt: (draft.investmentMode === 'ALL' ? draft.sharedInvestmentUsdt : selected?.investmentUsdt) || '',
      historyDays: 7, movementHours: 24, coveragePercentile: 90,
      demoMakerFeePct: draft.demoMakerFeePct ?? '', demoTakerFeePct: draft.demoTakerFeePct ?? '' });
    setResult(null); setError(''); setOpen(true);
  };
  const edit = (field, value) => { setInputs(current => ({ ...current, [field]: value })); setResult(null); setError(''); };
  const calculate = async () => {
    setBusy('calculate'); setError(''); setResult(null);
    try {
      const response = await api.calculateGridMarketStudy({
        ...inputs, symbol: inputs.symbol.trim().toUpperCase(), requestId: crypto.randomUUID(),
        demoMakerFeePct: inputs.demoMakerFeePct === '' ? null : inputs.demoMakerFeePct,
        demoTakerFeePct: inputs.demoTakerFeePct === '' ? null : inputs.demoTakerFeePct,
      });
      if (alive.current) setResult(response);
    } catch (failure) { if (alive.current) setError(failure.message); }
    finally { if (alive.current) setBusy(''); }
  };
  const save = async () => {
    setBusy('save'); setError('');
    try {
      const response = await api.saveGridMarketStudy(result.id);
      if (!alive.current) return;
      setResult(response);
      if (historyOpen) await loadHistory(1);
    } catch (failure) { if (alive.current) setError(failure.message); }
    finally { if (alive.current) setBusy(''); }
  };
  const apply = async () => {
    setBusy('apply'); setError('');
    try {
      await onApply(result);
      if (alive.current) setOpen(false);
    } catch (failure) { if (alive.current) setError(failure.message); }
    finally { if (alive.current) setBusy(''); }
  };
  const show = async (id) => {
    setBusy('detail'); setHistoryError('');
    try {
      const response = await api.getGridMarketStudy(id);
      if (!alive.current) return;
      setInputs({ ...response.inputs, demoMakerFeePct: response.inputs.demoMakerFeePct ?? '', demoTakerFeePct: response.inputs.demoTakerFeePct ?? '' });
      setResult(response); setError(''); setOpen(true);
    } catch (failure) { if (alive.current) setHistoryError(failure.message); }
    finally { if (alive.current) setBusy(''); }
  };
  const invalid = !inputs?.symbol?.trim() || !Number.isFinite(Number(inputs.marginUsdt)) || Number(inputs.marginUsdt) <= 0
    || !Number.isFinite(Number(inputs.leverage)) || Number(inputs.leverage) < 1 || Number(inputs.leverage) > 100
    || inputs.minimumNetUsdt === '' || !Number.isFinite(Number(inputs.minimumNetUsdt)) || Number(inputs.minimumNetUsdt) < 0
    || !Number.isInteger(Number(inputs.coveragePercentile)) || Number(inputs.coveragePercentile) < 50 || Number(inputs.coveragePercentile) > 100;

  return <Box>
    <Stack direction={{ xs: 'column', md: 'row' }} spacing={1.5} alignItems={{ md: 'center' }}>
      <Box sx={{ flexGrow: 1 }}>{heading}</Box>
      <Stack direction="row" spacing={1} useFlexGap alignItems="center" sx={{ minWidth: 0, overflowX: 'auto', scrollbarWidth: 'thin', scrollbarColor: (theme) => `${theme.palette.divider} transparent`, pb: { xs: .5, md: 0 }, '& > .MuiButton-root': { flexShrink: 0, whiteSpace: 'nowrap' } }}>
      {marketAction}
      <Button variant="contained" startIcon={<CalculateOutlinedIcon />} disabled={Boolean(busy)} onClick={start}>Calculate using market data</Button>
      <Button variant="outlined" disabled={historyLoading || Boolean(busy)} onClick={() => { setHistoryOpen(value => !value); if (!historyOpen) loadHistory(1); }}>Calculation history</Button>
      </Stack>
    </Stack>
    {historyOpen ? <Box sx={{ mt: 2 }}>
      {historyError ? <Alert severity="warning" action={<Button onClick={() => loadHistory(page)}>Retry</Button>}>{historyError}</Alert> : null}
      {historyLoading ? <CircularProgress size={22} /> : null}
      <TableContainer><Table size="small"><TableHead><TableRow>{['Calculation date', 'Coin', 'Market/history', 'Margin/leverage', 'Width', 'Cells/step', 'Cell NET', 'Market drawdown', ''].map(label => <TableCell key={label}>{label}</TableCell>)}</TableRow></TableHead><TableBody>
        {history.map(item => <TableRow key={item.id}>
          <TableCell>{date(item.calculatedAt)}</TableCell><TableCell>{item.symbol}</TableCell>
          <TableCell>{item.exchange} {item.tradingMode} · {item.inputs.historyDays}d</TableCell>
          <TableCell>{number(item.inputs.marginUsdt, 2)} / {item.inputs.leverage}×</TableCell>
          <TableCell>{number(item.plan?.rangePct ?? item.market.targetWidthPct)}%</TableCell>
          <TableCell>{item.plan ? `${item.plan.gridCount} / ${number(item.plan.stepPct, 4)}%` : 'No valid grid'}</TableCell>
          <TableCell>{item.plan ? `${number(item.plan.worstCell.netUsdt, 4)} USDT` : '—'}</TableCell>
          <TableCell>{number(item.market.maxCloseDrawdownPct)}%</TableCell>
          <TableCell><Button size="small" disabled={Boolean(busy)} onClick={() => show(item.id)}>Open</Button></TableCell>
        </TableRow>)}
        {!history.length && !historyLoading && !historyError ? <TableRow><TableCell colSpan={9}>There are no saved calculations yet.</TableCell></TableRow> : null}
      </TableBody></Table></TableContainer>
      <Stack direction="row" spacing={1} justifyContent="flex-end" sx={{ mt: 1 }}><Button disabled={page <= 1 || historyLoading} onClick={() => loadHistory(page - 1)}>Back</Button><Typography sx={{ py: 1 }}>Page {page}</Typography><Button disabled={!hasMore || historyLoading} onClick={() => loadHistory(page + 1)}>Next</Button></Stack>
    </Box> : null}
    <Dialog open={open} onClose={() => !busy && setOpen(false)} fullWidth maxWidth="md">
      <DialogTitle>Calculate a grid using market data</DialogTitle>
      <DialogContent>
        {inputs ? <Stack spacing={2} sx={{ mt: 1 }}>
          <Autocomplete freeSolo options={options} inputValue={inputs.symbol} disabled={Boolean(busy)} onInputChange={(_event, value) => edit('symbol', value.toUpperCase())}
            renderInput={params => <TextField {...params} label="Coin" placeholder="SOLUSDT" />} />
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(3,1fr)' }, gap: 2 }}>
            <TextField type="number" label="Minimum NET/cell, USDT" value={inputs.minimumNetUsdt} disabled={Boolean(busy)} onChange={event => edit('minimumNetUsdt', event.target.value)} />
            <TextField type="number" label="Leverage" value={inputs.leverage} disabled={Boolean(busy)} onChange={event => edit('leverage', event.target.value)} />
            <TextField type="number" label="Margin, USDT" value={inputs.marginUsdt} disabled={Boolean(busy)} onChange={event => edit('marginUsdt', event.target.value)} />
          </Box>
          <Typography variant="body2" color="text.secondary">history: {inputs.historyDays}d · price movements over {inputs.movementHours}h · coverage {inputs.coveragePercentile}%. Fee rates are retrieved from the selected account.</Typography>
          <Accordion expanded={advanced} onChange={(_event, value) => setAdvanced(value)} disableGutters elevation={0} sx={{ border: '1px solid', borderColor: 'divider' }}>
            <AccordionSummary expandIcon={<ExpandMoreOutlinedIcon />}>History Options</AccordionSummary>
            <AccordionDetails><Stack spacing={2}>
              <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(3,1fr)' }, gap: 2 }}>
                <TextField select label="Period of history" value={inputs.historyDays} disabled={Boolean(busy)} onChange={event => edit('historyDays', event.target.value)}>{[[1, '24 hours'], [7, '7 days'], [30, '30 days']].map(([value, label]) => <MenuItem key={value} value={value}>{label}</MenuItem>)}</TextField>
                <TextField select label="Price movement window" value={inputs.movementHours} disabled={Boolean(busy)} onChange={event => edit('movementHours', event.target.value)}>{[4, 24].map(value => <MenuItem key={value} value={value}>{value} hours</MenuItem>)}</TextField>
                <TextField type="number" label="History coverage, %" helperText="50–100%; not a probability of the future" value={inputs.coveragePercentile} disabled={Boolean(busy)} onChange={event => edit('coveragePercentile', event.target.value)} />
              </Box>
              {draft.demoMakerFeePct != null || draft.demoTakerFeePct != null ? <Typography variant="caption" color="text.secondary">Demo: saved manual fee rates are used only when the exchange does not confirm its rates.</Typography> : null}
              <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 2 }}>
                <TextField type="number" label="Demo maker, % (if no data)" value={inputs.demoMakerFeePct} disabled={Boolean(busy)} onChange={event => edit('demoMakerFeePct', event.target.value)} />
                <TextField type="number" label="Demo taker, % (if no data)" value={inputs.demoTakerFeePct} disabled={Boolean(busy)} onChange={event => edit('demoTakerFeePct', event.target.value)} />
              </Box>
            </Stack></AccordionDetails>
          </Accordion>
          {error ? <EventNotice severity="error">{error}</EventNotice> : null}
          {busy === 'calculate' ? <Stack direction="row" spacing={1} alignItems="center"><CircularProgress size={22} /><Typography>Retrieving market data and fees, and checking grid configurations…</Typography></Stack> : null}
          {result ? <StudyResult result={result} /> : null}
        </Stack> : null}
      </DialogContent>
      <DialogActions sx={{ px: 3, py: 2, flexWrap: 'wrap', gap: 1 }}>
        <Button disabled={Boolean(busy)} onClick={() => setOpen(false)}>Close</Button>
        <Button variant="outlined" disabled={Boolean(busy) || invalid} onClick={calculate}>{result ? 'Recalculate' : 'Calculate'}</Button>
        {result ? <Button startIcon={<SaveOutlinedIcon />} variant="outlined" disabled={Boolean(busy) || disabled || result.saved} onClick={save}>{result.saved ? 'Saved in history' : 'Save calculation'}</Button> : null}
        {result ? <Button variant="contained" disabled={Boolean(busy) || disabled || !result.normal} onClick={apply}>{running ? 'To the add form' : 'Apply to Grid form'}</Button> : null}
      </DialogActions>
    </Dialog>
  </Box>;
}
