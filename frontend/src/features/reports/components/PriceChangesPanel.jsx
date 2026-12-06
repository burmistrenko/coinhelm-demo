import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Accordion, AccordionDetails, AccordionSummary, Alert, Autocomplete, Box, Button,
  Checkbox, CircularProgress, Stack, Table, TableBody, TableCell, TableContainer, TableHead,
  TableRow, TextField, ToggleButton, ToggleButtonGroup, Tooltip, Typography,
} from '@mui/material';
import ExpandMoreOutlinedIcon from '@mui/icons-material/ExpandMoreOutlined';
import { useAccount } from '../../../app/AccountContext';
import { createAccountApi } from '../../../api/client';
import { canUseTradingModules } from '../../exchange/exchangeCapabilities';
import { coinName, marketOptions, normalizeSymbol, sortMarketSymbols } from '../../market/marketComparison';
import { reportMoney, reportSignedMoney } from '../analysisReports';

const date = (value, dayOnly = false) => !value ? '—' : dayOnly
  ? new Date(value).toLocaleDateString('en-US', { year: '2-digit', month: '2-digit', day: '2-digit', timeZone: 'UTC' })
  : new Date(value).toLocaleString('en-US', { year: '2-digit', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
function ValueDate({ value, at, dayOnly = false, percent = false, fromAt }) {
  return <Tooltip title={fromAt ? `${date(fromAt)} to ${date(at)}` : ''}><Box>
    <Box fontWeight={700}>{value == null ? '—' : percent ? `${reportSignedMoney(value)} %` : reportMoney(value, 8)}</Box>
    <Typography component="div" variant="caption" color="text.secondary">{date(at, dayOnly)}</Typography>
  </Box></Tooltip>;
}
function PriceChangesWorkspace({ account }) {
  const api = useMemo(() => createAccountApi(account.id), [account.id]);
  const [symbols, setSymbols] = useState(['BTCUSDT', 'ETHUSDT', 'SOLUSDT']);
  const [period, setPeriod] = useState('7d');
  const [rows, setRows] = useState([]);
  const [errors, setErrors] = useState({});
  const [busy, setBusy] = useState(false);
  const requestRef = useRef(0);
  useEffect(() => () => { requestRef.current += 1; }, []);
  const clearResults = () => { requestRef.current += 1; setRows([]); setErrors({}); setBusy(false); };
  const calculate = async () => {
    const id = ++requestRef.current;
    setRows([]); setErrors({}); setBusy(true);
    // Load coins successively to keep history pagination from bursting API limits.
    for (const symbol of symbols) {
      if (requestRef.current !== id) break;
      try {
        const row = await api.getPriceChanges(symbol, period);
        if (requestRef.current === id) setRows((current) => [...current, row]);
      } catch (failure) {
        if (requestRef.current === id) setErrors((current) => ({ ...current, [symbol]: failure.message }));
      }
    }
    if (requestRef.current === id) setBusy(false);
  };
  const options = useMemo(() => sortMarketSymbols([...marketOptions, ...symbols]), [symbols]);
  return <Stack spacing={2}>
    <Typography variant="body2" color="text.secondary">USDT perpetual contract history on {account.exchange} · {account.title}. Historical extremes - for the entire available history of this exchange; dates to day (UTC). For the selected period, minute candles are used; the partial first minute of the window is skipped. The maximum decline and rise are between the earlier and subsequent extremes in different minutes; date - reaching the final extremum.</Typography>
    <Stack direction={{ xs: 'column', md: 'row' }} spacing={1} alignItems={{ md: 'center' }}>
      <Autocomplete multiple freeSolo disableCloseOnSelect options={options} value={symbols}
        onChange={(_, values) => { clearResults(); setSymbols(sortMarketSymbols(values.map(normalizeSymbol).filter(Boolean))); }}
        getOptionLabel={(symbol) => `${coinName(symbol)} / USDT`}
        renderOption={(props, symbol, { selected }) => { const { key, ...rest } = props; return <li key={symbol} {...rest}><Checkbox checked={selected} sx={{ mr: 1 }} />{coinName(symbol)} / USDT</li>; }}
        renderInput={(params) => <TextField {...params} size="small" label="Coins" placeholder="Select or enter ticker" />} limitTags={3} sx={{ flexGrow: 1, minWidth: 240 }} />
      <ToggleButtonGroup exclusive size="small" value={period} onChange={(_, value) => { if (value) { clearResults(); setPeriod(value); } }}>
        <ToggleButton value="24h">24 hours</ToggleButton><ToggleButton value="7d">7 days</ToggleButton><ToggleButton value="30d">30 days</ToggleButton>
      </ToggleButtonGroup>
      <Button variant="contained" onClick={calculate} disabled={busy || !symbols.length} startIcon={busy ? <CircularProgress size={16} color="inherit" /> : null}>{busy ? 'Loading...' : 'Calculate'}</Button>
    </Stack>
    {busy ? <Typography variant="body2" color="text.secondary">Loading history: done {rows.length + Object.keys(errors).length} of {symbols.length}. Loading 30 days of data may take longer.</Typography> : null}
    {Object.entries(errors).map(([symbol, error]) => <Alert severity="warning" key={symbol}>{symbol}: {error}</Alert>)}
    {rows.filter((row) => !row.selected.complete).map((row) => <Alert key={row.symbol} severity="warning">{row.symbol}: available {row.selected.candles} of {row.selected.expectedCandles} minute candles. The values ​​are calculated based on the accessible part of the period.</Alert>)}
    {rows.length ? <>
      <Typography variant="caption" color="text.secondary">Prices are USDT. Period dates are local time. The exact tick time inside the candle is unknown. Current price — the last price of the exchange at the time of the request; the current unfinished candle can participate.</Typography>
      <TableContainer><Table size="small" aria-label="Price changes" sx={{ minWidth: 1050, '& th, & td': { px: 1, fontSize: 12, fontVariantNumeric: 'tabular-nums' } }}>
        <TableHead><TableRow><TableCell>Coin</TableCell><TableCell align="right">Min. for the period<br />Date</TableCell><TableCell align="right">Max. for the period<br />Date</TableCell><TableCell align="right">Now<br />USDT</TableCell><TableCell align="right">All-time low<br />Date</TableCell><TableCell align="right">All-time high<br />Date</TableCell><TableCell align="right">Max. fall<br />Date</TableCell><TableCell align="right">Max. rise<br />Date</TableCell></TableRow></TableHead>
        <TableBody>{rows.map((row) => <TableRow key={row.symbol}>
          <TableCell><Box fontWeight={800}>{row.symbol}</Box><Tooltip title={`History available from ${date(row.historical.from, true)}; ${row.historical.candles} daily candles`}><Typography variant="caption" color="text.secondary">{row.exchange}</Typography></Tooltip></TableCell>
          <TableCell align="right"><ValueDate value={row.selected.low} at={row.selected.lowAt} /></TableCell>
          <TableCell align="right"><ValueDate value={row.selected.high} at={row.selected.highAt} /></TableCell>
          <TableCell align="right"><Box fontWeight={800}>{reportMoney(row.currentPrice, 8)}</Box><Typography variant="caption" color="text.secondary">{date(row.calculatedAt)}</Typography></TableCell>
          <TableCell align="right"><ValueDate value={row.historical.low} at={row.historical.lowAt} dayOnly /></TableCell>
          <TableCell align="right"><ValueDate value={row.historical.high} at={row.historical.highAt} dayOnly /></TableCell>
          <TableCell align="right" sx={{ color: 'error.main' }}><ValueDate value={row.selected.fallPct} at={row.selected.fallAt} fromAt={row.selected.fallFromAt} percent /></TableCell>
          <TableCell align="right" sx={{ color: 'success.main' }}><ValueDate value={row.selected.risePct} at={row.selected.riseAt} fromAt={row.selected.riseFromAt} percent /></TableCell>
        </TableRow>)}</TableBody>
      </Table></TableContainer>
    </> : !busy && !Object.keys(errors).length ? <Typography color="text.secondary">Select coins and period, then click "Calculate".</Typography> : null}
  </Stack>;
}
export default function PriceChangesPanel() {
  const { account, loading, error } = useAccount();
  const [expanded, setExpanded] = useState(false);
  return <Accordion expanded={expanded} onChange={(_, open) => setExpanded(open)} disableGutters elevation={0} sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 1, '&:before': { display: 'none' } }}>
    <AccordionSummary expandIcon={<ExpandMoreOutlinedIcon />} aria-controls="price-changes-content" id="price-changes-heading"><Typography variant="h6" fontWeight={900}>Price changes</Typography></AccordionSummary>
    {expanded ? <AccordionDetails id="price-changes-content">{loading ? <Typography>Loading accounts…</Typography> : error ? <EventNotice severity="warning">{error}</EventNotice> : account && canUseTradingModules(account) ? <PriceChangesWorkspace key={account.id} account={account} /> : <Alert severity="info">Select a verified exchange account from the top menu.</Alert>}</AccordionDetails> : null}
  </Accordion>;
}
