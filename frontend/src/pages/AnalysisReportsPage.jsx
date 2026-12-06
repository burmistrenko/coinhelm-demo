import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Accordion, AccordionDetails, AccordionSummary, Alert, Autocomplete, Box, Button, Checkbox, Chip, CircularProgress,
  MenuItem, Stack,
  TextField, Typography,
} from '@mui/material';
import ExpandMoreOutlinedIcon from '@mui/icons-material/ExpandMoreOutlined';
import { useAccount } from '../app/AccountContext';
import { createAccountApi } from '../api/client';
import { LifebuoyReports, useLifebuoyHistory } from '../features/grid/components/LifebuoyReports';
import GridCycleReport from '../features/grid/components/GridCycleReport';
import MarketAnalysisPanel from '../features/market/components/MarketAnalysisPanel';
import PriceChangesPanel from '../features/reports/components/PriceChangesPanel';
import GridOpportunitiesPanel from '../features/grid/components/GridOpportunitiesPanel';
import { canUseTradingModules } from '../features/exchange/exchangeCapabilities';
import { CompletedProcessPicker, CompletedProcessTable } from '../features/reports/components/CompletedProcessReport';
import CompletedCoinCharts from '../features/reports/components/CompletedCoinCharts';
import { CALCULATOR, GRID, completedProcessNet, completedProcessRows, rankCompletedCoins } from '../features/reports/completedProcessReport';
import { normalizeSymbol } from '../features/market/marketComparison';
import { mergeAccountGridHistory, reportSignedMoney, selectReportAccounts, sortReportGrids } from '../features/reports/analysisReports';

const historyLoaders = {
  [GRID]: (api, id) => api.getMultiGridHistory(id),
  [CALCULATOR]: (api, id) => api.getCalculatorHistory(id),
};
const allProcesses = [GRID, CALCULATOR];
const historyKey = (account, process) => `${account.id}:${process}`;
const accountLabel = (account) => `${account.title} · ${account.exchange} · ${account.tradingMode === 'LIVE' ? 'Live' : 'Demo'}`;

export default function AnalysisReportsPage() {
  const { accounts, loading: accountsLoading, error: accountsError, reload } = useAccount();
  const eligibleAccounts = useMemo(() => accounts.filter(canUseTradingModules), [accounts]);
  // undefined selects the first available account; null explicitly selects all.
  const [expanded, setExpanded] = useState(false);
  const [selectedIds, setSelectedIds] = useState(undefined);
  const selectedAccounts = useMemo(() => selectReportAccounts(eligibleAccounts, selectedIds), [eligibleAccounts, selectedIds]);
  const [processes, setProcesses] = useState([GRID]);
  const showGrid = processes.includes(GRID);
  const lifebuoyHistory = useLifebuoyHistory(selectedAccounts.map((account) => account.id), expanded && showGrid);
  const [history, setHistory] = useState({});
  const sources = useMemo(() => selectedAccounts.flatMap((account) => allProcesses.map((process) => ({
    account, process, key: historyKey(account, process),
  }))), [selectedAccounts]);
  const [refresh, setRefresh] = useState(0);
  const [tableSort, setTableSort] = useState({ field: null, direction: 'desc' });
  const [completedPeriod, setCompletedPeriod] = useState('ALL');
  const [selectedSymbols, setSelectedSymbols] = useState([]);
  const [completedDateFrom, setCompletedDateFrom] = useState('');
  const [completedDateTo, setCompletedDateTo] = useState('');
  const [cycleReport, setCycleReport] = useState(null);
  const [cycleReportLoading, setCycleReportLoading] = useState(false);
  const [cycleReportError, setCycleReportError] = useState('');
  const reportRequestRef = useRef(0);

  useEffect(() => {
    if (!sources.length) return undefined;
    let active = true;
    const inFlight = new Set();
    const loadHistories = () => {
      for (const { account, process, key } of sources) {
        if (inFlight.has(key)) continue;
        inFlight.add(key);
        historyLoaders[process](createAccountApi(account.id), account.id).then((response) => {
          if (active) setHistory((previous) => ({ ...previous, [key]: response }));
        }).catch((error) => {
          if (active) setHistory((previous) => ({ ...previous, [key]: { error: error.message } }));
        }).finally(() => inFlight.delete(key));
      }
    };
    loadHistories();
    // Same display refresh interval as the Grid page; archive hydration is asynchronous.
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'hidden') loadHistories();
    }, 30000);
    return () => { active = false; window.clearInterval(timer); };
  }, [sources, refresh]);
  useEffect(() => () => { reportRequestRef.current += 1; }, []);

  const openCycleReport = async (row, { refresh = false } = {}) => {
    const requestId = ++reportRequestRef.current;
    if (!refresh) {
      setCycleReport({ cycle: { ...row, exchange: row.reportAccount.exchange }, plan: {}, levels: [], orders: [] });
      setCycleReportLoading(true);
    }
    setCycleReportError('');
    try {
      const accountApi = createAccountApi(row.reportAccount.id);
      const report = await accountApi.getMultiGridCycleReport(row.reportAccount.id, row.run_id, row.symbol, row.cycle_number);
      if (requestId === reportRequestRef.current) setCycleReport(report);
    } catch (error) {
      if (requestId === reportRequestRef.current) setCycleReportError(error.message);
    } finally {
      if (requestId === reportRequestRef.current) setCycleReportLoading(false);
    }
  };
  const closeCycleReport = () => {
    reportRequestRef.current += 1;
    setCycleReport(null);
    setCycleReportLoading(false);
  };
  const filters = { period: completedPeriod, symbols: selectedSymbols, dateFrom: completedDateFrom, dateTo: completedDateTo };
  const gridRows = mergeAccountGridHistory(selectedAccounts, Object.fromEntries(selectedAccounts.map((account) => [
    account.id, history[historyKey(account, GRID)]?.items || [],
  ])));
  const calculatorRows = selectedAccounts.flatMap((account) => (history[historyKey(account, CALCULATOR)]?.items || [])
    .map((row) => ({ ...row, reportAccount: account })));
  const report = completedProcessRows(gridRows, calculatorRows, processes, undefined, filters);
  const completedSymbols = [...new Set([
    ...report.symbols, ...(showGrid ? lifebuoyHistory.rows.map((row) => normalizeSymbol(row.symbol)) : []),
    ...selectedSymbols,
  ].filter(Boolean))].sort();
  const invalidCompletedDateRange = completedPeriod === 'CUSTOM' && completedDateFrom && completedDateTo && completedDateFrom > completedDateTo;
  const chartRows = completedProcessRows(gridRows, calculatorRows, allProcesses, undefined, { ...filters, symbols: [] });
  const ranking = rankCompletedCoins(invalidCompletedDateRange ? [] : chartRows.shown);
  const filteredCompleted = invalidCompletedDateRange ? [] : report.shown;
  const sortedCompleted = sortReportGrids(filteredCompleted, tableSort, (row) => row.net);
  const changeTableSort = (field) => setTableSort((previous) => ({
    field,
    direction: previous.field === field ? (previous.direction === 'asc' ? 'desc' : 'asc') : field === 'net' ? 'desc' : 'asc',
  }));
  const netSummary = invalidCompletedDateRange ? completedProcessNet([]) : report;
  const loadingSources = sources.filter(({ key }) => !history[key] || history[key].historyStatus === 'LOADING');
  const loadingCount = loadingSources.filter(({ process }) => processes.includes(process)).length;
  const historyWarnings = sources.flatMap(({ account, process, key }) => {
    const result = history[key];
    const message = result?.error || result?.historyWarning
      || (result?.historyStatus === 'UNAVAILABLE' ? 'Exchange history is temporarily unavailable.' : '');
    return message ? [{ key, account, process, message }] : [];
  });
  const warnings = historyWarnings.filter(({ process }) => processes.includes(process));
  const incomplete = Boolean(accountsError || accountsLoading || loadingCount || netSummary.missingNet || warnings.length);

  return <Stack spacing={3} sx={{ '& .MuiAccordionSummary-root .MuiTypography-root': { fontSize: '1rem', lineHeight: 1.5 } }}>
    <Typography variant="h5" fontWeight={900}>Analysis and reports</Typography>
    <Stack spacing={1.5}>
      {accountsError ? <Alert severity="warning" action={<Button color="inherit" onClick={reload}>Retry</Button>}>{accountsError}</Alert> : null}
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} useFlexGap flexWrap="wrap" alignItems={{ sm: 'center' }}>
        <Autocomplete multiple disableCloseOnSelect options={eligibleAccounts} value={selectedAccounts}
          loading={accountsLoading} getOptionLabel={accountLabel} isOptionEqualToValue={(option, value) => option.id === value.id}
          onChange={(_, values) => setSelectedIds(values.length === eligibleAccounts.length ? null : values.map((account) => account.id))}
          renderOption={(props, option, { selected }) => { const { key, ...rest } = props; return <li key={option.id} {...rest}><Checkbox checked={selected} sx={{ mr: 1 }} />{accountLabel(option)}</li>; }}
          renderInput={(params) => <TextField {...params} label="Accounts" placeholder={selectedAccounts.length ? '' : 'Select accounts'} size="small" />}
          noOptionsText="No accounts available" limitTags={2} sx={{ minWidth: 260, flexGrow: 1 }} />
        <Button onClick={() => setSelectedIds(null)}>All accounts (Live and Demo)</Button>
        <Button variant="outlined" disabled={accountsLoading || !sources.length} onClick={() => setRefresh((value) => value + 1)}>Refresh</Button>
          <TextField select size="small" label="Period" value={completedPeriod} onChange={(event) => setCompletedPeriod(event.target.value)} sx={{ minWidth: 190 }}>
            <MenuItem value="ALL">All loaded history</MenuItem><MenuItem value="TODAY">Today</MenuItem><MenuItem value="24H">Last 24 hours</MenuItem><MenuItem value="7D">Last 7 days</MenuItem><MenuItem value="30D">Last 30 days</MenuItem><MenuItem value="CUSTOM">Select dates</MenuItem>
          </TextField>
          {completedPeriod === 'CUSTOM' ? <><TextField size="small" type="date" label="From date" value={completedDateFrom} onChange={(event) => setCompletedDateFrom(event.target.value)} slotProps={{ inputLabel: { shrink: true }, htmlInput: { max: completedDateTo || undefined } }} /><TextField size="small" type="date" label="To date" value={completedDateTo} onChange={(event) => setCompletedDateTo(event.target.value)} slotProps={{ inputLabel: { shrink: true }, htmlInput: { min: completedDateFrom || undefined } }} /></> : null}
      </Stack>
      <CompletedCoinCharts ranking={ranking} hasAccounts={selectedAccounts.length > 0} invalidDates={invalidCompletedDateRange}
        loading={accountsLoading || loadingSources.length > 0}
        incomplete={Boolean(accountsError || loadingSources.length || chartRows.missingNet || historyWarnings.length)} />
    </Stack>
    <Accordion expanded={expanded} onChange={(_, open) => { setExpanded(open); if (!open) closeCycleReport(); }} disableGutters elevation={0} sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 1, '&:before': { display: 'none' } }}>
      <AccordionSummary expandIcon={<ExpandMoreOutlinedIcon />} aria-controls="completed-grids-content" id="completed-grids-heading">
        <Typography variant="h6" fontWeight={900}>Completed-process report</Typography>
      </AccordionSummary>
      {expanded ? <AccordionDetails id="completed-grids-content">
      <Box sx={{ textAlign: 'right', flexShrink: 0 }}>
          <Typography variant="body2" color="text.secondary">Total NET, USDT</Typography>
          <Typography variant="h5" fontWeight={900} color={Number(netSummary.net) > 0 ? 'success.main' : Number(netSummary.net) < 0 ? 'error.main' : 'text.primary'}>{reportSignedMoney(netSummary.net)}</Typography>
          {incomplete ? <Typography variant="caption" color="warning.main">According to available data</Typography> : null}
      </Box>
      {selectedAccounts.length ? <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap" aria-label="NET for selected accounts" sx={{ mt: 1.5 }}>
        {selectedAccounts.map((account) => {
          const rows = filteredCompleted.filter((item) => item.row.reportAccount.id === account.id);
          const { net, missingNet, tradeCount } = completedProcessNet(rows);
          return <Chip key={account.id} size="small" variant="outlined"
            label={`${accountLabel(account)} · ${reportSignedMoney(net)}${net == null ? '' : ' USDT'}${missingNet ? ` · NET confirmed for ${tradeCount - missingNet} of ${tradeCount}` : ''}`} />;
        })}
      </Stack> : null}
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>General NET summarizes the selected processes and accounts. For Bybit, the exchange NET is used, for Binance - NET with the current BNB rate. A dash means there is no confirmed amount.</Typography>
      {accountsLoading ? <Typography sx={{ mt: 2 }}>Loading accounts…</Typography> : !eligibleAccounts.length ? <Alert severity="info" sx={{ mt: 2 }}>Add and verify your Bybit or Binance account in the “Keys and Connections” section.</Alert> : null}
      {warnings.map(({ key, account, process, message }) => <Alert key={key} severity="warning" sx={{ mt: 1.5 }}>
        {accountLabel(account)} · {process}. {message}
      </Alert>)}
      {loadingCount ? <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 2 }}><CircularProgress size={18} /><Typography variant="body2">Loading history. The results are still incomplete.</Typography></Stack> : null}
      {!accountsLoading && eligibleAccounts.length > 0 && !selectedAccounts.length ? <Alert severity="info" sx={{ mt: 2 }}>Select at least one account.</Alert> : null}
      <Stack direction={{ xs: 'column', md: 'row' }} spacing={1.5} justifyContent="space-between" alignItems={{ xs: 'stretch', md: 'flex-end' }} sx={{ mt: 2, mb: 1.5 }}>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} useFlexGap flexWrap="wrap" alignItems={{ xs: 'stretch', sm: 'center' }}>
          <CompletedProcessPicker processes={processes} onChange={setProcesses} />
          <Autocomplete multiple disableCloseOnSelect size="small"
            options={completedSymbols} value={selectedSymbols}
            onChange={(_, value) => setSelectedSymbols(value)}
            noOptionsText="No coins" clearText="All coins" closeText="Close" openText="Select coins"
            renderOption={(props, symbol, { selected }) => {
              const { key, ...rest } = props;
              return <li key={key} {...rest}><Checkbox checked={selected} sx={{ mr: 1 }} />{symbol}</li>;
            }}
            renderInput={(params) => <TextField {...params} label="Coins" placeholder={selectedSymbols.length ? '' : 'All coins'} />}
            sx={{ minWidth: 260, maxWidth: 560, flex: 1 }} />
          {(completedPeriod !== 'ALL' || selectedSymbols.length > 0) ? <Button variant="text" onClick={() => { setCompletedPeriod('ALL'); setSelectedSymbols([]); setCompletedDateFrom(''); setCompletedDateTo(''); }}>Reset</Button> : null}
          <Typography variant="body2" color="text.secondary">Shown {filteredCompleted.length} of {report.count}</Typography>
        </Stack>
      </Stack>
      {invalidCompletedDateRange ? <Alert severity="warning" sx={{ mb: 1.5 }}>The From date cannot be later than the To date.</Alert> : null}
      {netSummary.missingNet ? <Alert severity="warning" sx={{ mb: 1.5 }}>
        For {netSummary.missingNet} of {netSummary.tradeCount} completed trades and cycles, NET is not yet confirmed. The total uses confirmed data.
      </Alert> : null}
      <CompletedProcessTable report={report} rows={sortedCompleted} loading={Boolean(loadingCount)}
        hasProcesses={Boolean(processes.length)} onOpenGrid={openCycleReport} showAccount sort={tableSort} onSort={changeTableSort} />
      {showGrid ? <LifebuoyReports history={lifebuoyHistory} filters={filters} /> : null}
      </AccordionDetails> : null}
    </Accordion>
    <MarketAnalysisPanel />
    <PriceChangesPanel />
    <GridOpportunitiesPanel />
    <GridCycleReport open={Boolean(cycleReport)} onClose={closeCycleReport} loading={cycleReportLoading} error={cycleReportError} report={cycleReport} onRefresh={cycleReport ? () => openCycleReport({ ...cycleReport.cycle, reportAccount: { id: cycleReport.reportAccountId, exchange: cycleReport.cycle.exchange } }, { refresh: true }) : undefined} />
  </Stack>;
}
