import { cycleNumberWithinLaunch } from '../../grid/gridCyclePolicy';
import { useEffect, useState } from 'react';
import {
  Alert, Autocomplete, Box, Button, Card, CardContent, Checkbox, Dialog, DialogActions, DialogContent,
  DialogTitle, MenuItem, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TableSortLabel,
  TextField, Typography,
} from '@mui/material';
import { reportMoney, reportSignedMoney } from '../analysisReports';
import { completedGridResultStatus, completedCycleFunding } from '../../grid/gridCycleReport';
import { completedGridStrategyLabel } from '../../grid/gridSellStrategy';
import { gridCloseMethodLabel } from '../../grid/gridStatus';
import { CALCULATOR, GRID, completedProcessRows } from '../completedProcessReport';

const processOptions = [GRID, CALCULATOR];
const emptyFilters = { period: 'ALL', symbol: 'ALL', dateFrom: '', dateTo: '' };
const periods = {
  ALL: 'All loaded history', TODAY: 'Today', '24H': 'Last 24 hours',
  '7D': 'Last 7 days', '30D': 'Last 30 days', CUSTOM: 'Select dates',
};
const calculatorStatus = {
  COMPLETED_TP: 'Take Profit', COMPLETED_SL: 'Stop Loss', COMPLETED_MANUAL: 'Manual',
  CLOSED_EXTERNALLY: 'Closed outside the Calculator', ENTRY_CANCELLED: 'Entry canceled',
};

function reportTime(value) {
  if (!value) return '—';
  const date = new Date(/^\d+$/.test(String(value)) ? Number(value) : value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('en-US');
}

function reportFees(fees) {
  return Object.entries(fees || {}).map(([asset, value]) => `${reportMoney(value, 8)} ${asset}`).join(' + ') || '—';
}

function CalculatorHistoryDetail({ row, account, onClose }) {
  const plan = row.plan || {};
  const close = row.closeFacts || {};
  const net = account?.exchange === 'BINANCE' ? close.netPnlMarketUsdt : close.closedPnl;
  const number = (value) => reportMoney(value, 8);
  const stopLoss = (value) => value != null && Number(value) === 0 ? 'Disabled' : number(value);
  const sections = [
    ['Trade', [
      ['Account', [account?.title, account?.exchange, account?.tradingMode === 'LIVE' ? 'Live' : 'Demo'].filter(Boolean).join(' · ')],
      ['Direction', row.direction], ['Entry type', row.orderKind === 'LIMIT' ? 'Limit PostOnly' : 'Market'],
      ['Order leverage', row.leverage != null ? `×${row.leverage}` : '—'],
      ['Order created', reportTime(row.createdAt)], ['Completion reason', calculatorStatus[row.status]],
      ['Completion time', reportTime(row.closedAt)],
      ['Entry filled quantity', number(row.filledQuantity)], ['Confirmed closing quantity', number(row.closedQuantity)],
      ['Average entry price', number(row.entryPrice)], ['Average closing price', number(row.exitPrice)],
      ['Latest TP, USDT', number(row.takeProfit)], ['Latest SL, USDT', stopLoss(row.stopLoss)],
    ]],
    ['Exchange result, USDT', [
      ['Gross', reportSignedMoney(close.grossPnlUsdt)], ['Fees by asset', reportFees(close.feeByAsset)],
      ['Entry fee', number(close.openFee)], ['Exit fee', number(close.closeFee)],
      ['Fee valued in USDT at current market prices', number(close.feeMarketUsdt)], ['NET', reportSignedMoney(net)],
    ]],
    ['Plan when creating a trade', [
      ['Entry price', number(plan.entryPrice)], ['TP, USDT', number(plan.takeProfit)], ['SL, USDT', stopLoss(plan.stopLoss)],
      ['TP, % from entry', number(plan.takeProfitPct)], ['SL, % from entry', number(plan.stopLossPct)],
      ['Quantity', number(plan.quantity)], ['Notional, USDT', number(plan.notional)], ['Margin, USDT', number(plan.margin)],
      ['Capital reserve, USDT', number(plan.capitalReserved)], ['Funding horizon, h', number(plan.fundingHours)],
      ['Funding estimate, USDT', number(plan.fundingCost)], ['Breakeven, USDT', number(plan.breakEvenPrice)],
      ['NET at TP, USDT', reportSignedMoney(plan.netAtTakeProfit)], ['Risk with SL, USDT', number(plan.plannedLossAtStopLoss)],
      ['Reward-to-risk ratio', number(plan.riskReward)], ['Entry fee, USDT', number(plan.entryFee)],
      ['TP fee, USDT', number(plan.takeProfitFee)], ['SL fee, USDT', number(plan.stopLossFee)], ['Fee rate source', plan.feeSource],
    ]],
  ];
  return <Dialog open onClose={onClose} fullWidth maxWidth="md">
    <DialogTitle>Calculator Report · {row.symbol}</DialogTitle>
    <DialogContent dividers>
      <Stack spacing={2}>
        {row.message ? <Alert severity="info">{row.message}</Alert> : null}
        {row.partialClose ? <Alert severity="warning">The exchange confirmed the result for the specified closing order only. The result for the entire trade is still unconfirmed.</Alert> : null}
        {sections.map(([title, fields]) => <Box key={title}>
          <Typography fontWeight={900} sx={{ mb: 1 }}>{title}</Typography>
          <Box component="dl" sx={{ m: 0, display: 'grid', gap: 1.5, gridTemplateColumns: { xs: '1fr 1fr', sm: 'repeat(3, minmax(0, 1fr))' } }}>
            {fields.map(([label, value]) => <Box key={label} sx={{ overflowWrap: 'anywhere' }}>
              <Typography component="dt" variant="caption" color="text.secondary">{label}</Typography>
              <Typography component="dd" variant="body2" sx={{ m: 0 }}>{value ?? '—'}</Typography>
            </Box>)}
          </Box>
        </Box>)}
      </Stack>
    </DialogContent>
    <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
  </Dialog>;
}

export function CompletedProcessPicker({ processes, onChange }) {
  return <Autocomplete multiple disableCloseOnSelect options={processOptions} value={processes}
    onChange={(_, value) => onChange(value)}
    renderOption={(props, option, { selected }) => {
      const { key, ...rest } = props;
      return <li key={key} {...rest}><Checkbox checked={selected} size="small" sx={{ mr: 1 }} />{option}</li>;
    }}
    renderInput={(params) => <TextField {...params} label="Process type" size="small" />}
    sx={{ minWidth: 270 }} />;
}

export function CompletedProcessTable({
  report, rows, loading, hasProcesses, calculatorOnly, account, onOpenGrid, showAccount, sort, onSort,
}) {
  const [openedKey, setOpenedKey] = useState(null);
  const opened = rows.find((item) => item.key === openedKey)?.row;
  const isBinance = account?.exchange === 'BINANCE';
  const showProcess = showAccount || calculatorOnly;
  const columnCount = 8 + Number(Boolean(showAccount)) + (showProcess ? 2 : 0);
  const { net } = report;
  const heading = (field, label) => onSort ? <TableSortLabel
    active={sort.field === field} direction={sort.field === field ? sort.direction : field === 'net' ? 'desc' : 'asc'}
    onClick={() => onSort(field)}>{label}</TableSortLabel> : label;
  return <>
    <TableContainer sx={{ maxHeight: 560 }}>
        <Table size="small" stickyHeader aria-label={calculatorOnly ? 'Calculator history' : showAccount ? 'Completed processes' : 'Completed Grids'}
          sx={{ minWidth: showAccount ? 1100 : 1000, '& td, & th': { fontVariantNumeric: 'tabular-nums' } }}>
          <TableHead><TableRow>
            {showAccount ? <TableCell>Account</TableCell> : null}
            <TableCell sortDirection={sort?.field === 'symbol' ? sort.direction : false}>{heading('symbol', 'Coin')}</TableCell>
            {showProcess ? <TableCell>Process</TableCell> : null}<TableCell>Completion reason</TableCell>
            <TableCell>Time</TableCell><TableCell align="right">Closing quantity</TableCell>
            {showProcess ? <TableCell align="right">Entry, USDT</TableCell> : null}
            <TableCell align="right">Exit, USDT</TableCell>
            <TableCell align="right">Gross, USDT</TableCell><TableCell align="right">Fee</TableCell>
            <TableCell align="right" sortDirection={sort?.field === 'net' ? sort.direction : false}>
              {heading('net', isBinance ? 'NET without funding, USDT' : 'NET, USDT')}
            </TableCell>
          </TableRow></TableHead>
          <TableBody>
            {rows.map((item) => {
              const { row } = item;
              const grid = item.process === GRID;
              const funding = grid ? completedCycleFunding(row) : null;
              const state = grid ? completedGridResultStatus(row, row.reportAccount ? row.reportAccount.exchange === 'BINANCE' : isBinance) : row.partialClose ? 'Only part of the quantity is confirmed' : null;
              return <TableRow key={item.key} hover>
                {showAccount ? <TableCell>
                  <Typography variant="body2" fontWeight={700}>{row.reportAccount.title}</Typography>
                  <Typography variant="caption" color="text.secondary">{row.reportAccount.exchange} · {row.reportAccount.tradingMode === 'LIVE' ? 'Live' : 'Demo'}</Typography>
                </TableCell> : null}
                <TableCell><Button size="small" sx={{ p: 0, minWidth: 0, fontWeight: 900, whiteSpace: 'nowrap' }}
                  aria-label={grid ? `Open report ${item.symbol}, cycle ${cycleNumberWithinLaunch(row) ?? 'unconfirmed'}` : `Open Calculator report ${item.symbol}`}
                  onClick={() => grid ? onOpenGrid(row) : setOpenedKey(item.key)}>{item.symbol}</Button>
                  {!showProcess ? <Typography display="block" variant="caption" color="text.secondary">{completedGridStrategyLabel(row)}</Typography> : null}
                </TableCell>
                {showProcess ? <TableCell>{item.process}<Typography display="block" variant="caption" color="text.secondary">
                  {grid ? completedGridStrategyLabel(row) : `${row.direction} · ${row.orderKind === 'LIMIT' ? 'PostOnly' : 'Market'}`}
                </Typography></TableCell> : null}
                <TableCell>{grid ? gridCloseMethodLabel(row.close_method, row.status) : calculatorStatus[row.status]}
                  {grid ? <Typography display="block" variant="caption" color="text.secondary">Cycle no. {cycleNumberWithinLaunch(row) ?? 'unconfirmed'} · cells {row.completed_cells ?? '—'}</Typography> : null}
                  {row.economicsAsOf ? <Typography display="block" variant="caption" color="text.secondary">Reconciled: {new Date(row.economicsAsOf).toLocaleString()}</Typography> : null}
                  {grid && row.lifebuoy_result?.closing_count > 0 ? <Typography display="block" variant="caption" color="text.secondary">Lifebuoy · closes: {row.lifebuoy_result.closing_count}</Typography> : null}
                  {state ? <Typography display="block" variant="caption" color="warning.main">{state}</Typography> : null}
                </TableCell>
                <TableCell sx={{ whiteSpace: 'nowrap' }}>{reportTime(item.closedAt)}</TableCell>
                <TableCell align="right">{reportMoney(item.quantity, 8)}</TableCell>
                {showProcess ? <TableCell align="right">{reportMoney(item.entryPrice, 8)}</TableCell> : null}
                <TableCell align="right">{reportMoney(item.exitPrice, 8)}</TableCell>
                <TableCell align="right">{reportSignedMoney(item.gross)}</TableCell>
                <TableCell align="right">{reportFees(item.fees)}</TableCell>
                <TableCell align="right" sx={{ fontWeight: 900, color: Number(item.net) > 0 ? 'success.main' : Number(item.net) < 0 ? 'error.main' : 'text.primary' }}>{reportSignedMoney(item.net)}
                  {funding ? <>
                    <Typography display="block" variant="caption" color="text.secondary">Funding: {funding.funding == null ? 'Unconfirmed' : `${reportSignedMoney(funding.funding)} USDT`}</Typography>
                    <Typography display="block" variant="caption" color="text.secondary">With funding{funding.estimated ? ' · BNB valuation' : ''}: {funding.total == null ? 'Unconfirmed' : `${reportSignedMoney(funding.total)} USDT`}</Typography>
                  </> : null}
                  {row.economicsAsOf ? <Typography display="block" variant="caption" color="text.secondary">Reconciled: {new Date(row.economicsAsOf).toLocaleString()}</Typography> : null}
                  {grid && row.lifebuoy_result?.closing_count > 0 ? <Typography display="block" variant="caption" color="text.secondary">Including lifebuoy: {row.lifebuoy_result.net_usdt == null ? 'Unconfirmed' : `${reportSignedMoney(row.lifebuoy_result.net_usdt)} USDT`}</Typography> : null}
                </TableCell>
              </TableRow>;
            })}
            {rows.length ? <TableRow sx={{ '& td': { fontWeight: 900, borderTop: '2px solid', borderColor: 'divider', bgcolor: 'action.hover' } }}>
              <TableCell colSpan={columnCount - 3}>Total according to confirmed data</TableCell>
              <TableCell align="right">{reportSignedMoney(report.gross)}</TableCell>
              <TableCell align="right">{reportFees(report.fees)}</TableCell>
              <TableCell align="right">{reportSignedMoney(net)}</TableCell>
            </TableRow> : <TableRow><TableCell colSpan={columnCount} sx={{ textAlign: 'center', color: 'text.secondary', py: 4 }}>
              {loading ? 'Loading history…' : hasProcesses ? 'There are no records for the selected filters.' : 'Select the process type.'}
            </TableCell></TableRow>}
          </TableBody>
        </Table>
      </TableContainer>
    {opened ? <CalculatorHistoryDetail row={opened} account={opened.reportAccount || account} onClose={() => setOpenedKey(null)} /> : null}
  </>;
}

export default function CompletedProcessReport({
  api, account, calculatorOnly = false, gridRows = [], gridLoading, gridError, reloadGrid,
  onOpenGrid,
}) {
  const [filters, setFilters] = useState(emptyFilters);
  const [calculator, setCalculator] = useState(null);
  const [calculatorError, setCalculatorError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const accountId = account?.id;

  useEffect(() => {
    if (!calculatorOnly || !accountId) return undefined;
    let active = true;
    let busy = false;
    const load = async () => {
      if (busy || document.visibilityState === 'hidden') return;
      busy = true;
      try {
        const result = await api.getCalculatorHistory(accountId);
        if (active) { setCalculator(result); setCalculatorError(''); }
      } catch (error) {
        if (active) setCalculatorError(error.message);
      } finally {
        busy = false;
      }
    };
    void load();
    const timer = window.setInterval(load, 30000);
    document.addEventListener('visibilitychange', load);
    return () => {
      active = false;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', load);
    };
  }, [api, accountId, calculatorOnly, refresh]);

  const refreshReport = () => {
    if (calculatorOnly) setRefresh((value) => value + 1);
    else reloadGrid?.();
  };
  const setFilter = (name, value) => setFilters((previous) => ({ ...previous, [name]: value }));
  const invalidDates = filters.period === 'CUSTOM' && filters.dateFrom && filters.dateTo && filters.dateFrom > filters.dateTo;
  const report = completedProcessRows(gridRows, calculator?.items || [], [calculatorOnly ? CALCULATOR : GRID], account?.exchange, filters);
  const { count, tradeCount, missingNet, net, symbols } = report;
  const rows = invalidDates ? [] : report.shown;
  const visibleSymbols = filters.symbol !== 'ALL' && !symbols.includes(filters.symbol) ? [filters.symbol, ...symbols] : symbols;
  const loading = calculatorOnly ? !calculator && !calculatorError : gridLoading;
  const pending = loading || (calculatorOnly ? calculatorError || calculator?.historyStatus === 'LOADING' : gridError);
  const warning = calculatorOnly && (calculatorError || calculator?.historyWarning
    || (calculator?.historyStatus === 'UNAVAILABLE' && 'Calculator exchange history is temporarily unavailable.'));
  const isBinance = account?.exchange === 'BINANCE';
  return <Card variant="outlined"><CardContent>
    <Stack spacing={1.5}>
      <Box>
        <Typography variant="h6" fontWeight={900}>{calculatorOnly ? 'Calculator Report' : 'Completed Grids'}</Typography>
        <Typography variant="body2" color="text.secondary">
          {isBinance
            ? 'Trading NET excludes funding and INSURANCE_CLEAR. Funding and the total including funding are shown separately when reconciled. BNB is valued at the saved reconciliation price: this is not the historical USDT fee equivalent in exchange PnL.'
            : 'NET uses reconciled Bybit closing fills. Gross includes allocated funding.'}
        </Typography>
      </Box>
      <Stack direction={{ xs: 'column', md: 'row' }} spacing={1} useFlexGap flexWrap="wrap" alignItems={{ md: 'center' }}>
        <TextField select size="small" label="Period" value={filters.period} onChange={(event) => setFilter('period', event.target.value)} sx={{ minWidth: 190 }}>
          {Object.entries(periods).map(([value, label]) => <MenuItem key={value} value={value}>{label}</MenuItem>)}
        </TextField>
        {filters.period === 'CUSTOM' ? <>
          <TextField size="small" type="date" label="From date" value={filters.dateFrom} onChange={(event) => setFilter('dateFrom', event.target.value)} slotProps={{ inputLabel: { shrink: true }, htmlInput: { max: filters.dateTo || undefined } }} />
          <TextField size="small" type="date" label="To date" value={filters.dateTo} onChange={(event) => setFilter('dateTo', event.target.value)} slotProps={{ inputLabel: { shrink: true }, htmlInput: { min: filters.dateFrom || undefined } }} />
        </> : null}
        <TextField select size="small" label="Coin" value={filters.symbol} onChange={(event) => setFilter('symbol', event.target.value)} sx={{ minWidth: 155 }}>
          <MenuItem value="ALL">All coins</MenuItem>
          {visibleSymbols.map((symbol) => <MenuItem key={symbol} value={symbol}>{symbol}</MenuItem>)}
        </TextField>
        {filters.period !== 'ALL' || filters.symbol !== 'ALL' ? <Button onClick={() => setFilters(emptyFilters)}>Reset</Button> : null}
        <Button onClick={refreshReport} disabled={loading}>Refresh</Button>
        <Typography variant="body2" color="text.secondary" sx={{ flexGrow: 1 }}>Shown {rows.length} of {count}</Typography>
        <Typography fontWeight={900} sx={{ whiteSpace: 'nowrap' }}>
          {isBinance ? 'NET at market value' : 'Total NET'} · {reportSignedMoney(invalidDates ? null : net)} USDT
        </Typography>
      </Stack>
      {gridError ? <Alert severity="warning">{gridError}</Alert> : null}
      {warning ? <Alert severity="warning">{warning}</Alert> : null}
      {invalidDates ? <Alert severity="warning">The From date cannot be later than the To date.</Alert> : null}
      {!invalidDates && (pending || missingNet > 0) ? <Alert severity="info">
        {pending ? 'Some history is still loading or temporarily unavailable. ' : ''}
        {missingNet ? `NET is not yet confirmed for ${missingNet} of ${tradeCount} completed ${calculatorOnly ? 'trades' : 'cycles'}. ` : ''}
        The result is shown based on confirmed data.
      </Alert> : null}
      <CompletedProcessTable report={report} rows={rows} loading={loading} hasProcesses
        calculatorOnly={calculatorOnly} account={account} onOpenGrid={onOpenGrid} />
    </Stack>
  </CardContent></Card>;
}
