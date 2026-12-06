import { cycleNumberWithinLaunch } from '../../grid/gridCyclePolicy';
import { useState } from 'react';
import {
  Alert, Box, Button, Card, CardContent, MenuItem, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TableSortLabel,
  TextField, Typography,
} from '@mui/material';
import { reportMoney, reportSignedMoney } from '../analysisReports';
import { completedGridResultStatus, completedCycleFunding } from '../../grid/gridCycleReport';
import { completedGridStrategyLabel } from '../../grid/gridSellStrategy';
import { gridCloseMethodLabel } from '../../grid/gridStatus';
import { completedProcessRows } from '../completedProcessReport';

const emptyFilters = { period: 'ALL', symbol: 'ALL', dateFrom: '', dateTo: '' };
const periods = {
  ALL: 'All loaded history', TODAY: 'Today', '24H': 'Last 24 hours',
  '7D': 'Last 7 days', '30D': 'Last 30 days', CUSTOM: 'Select dates',
};
function reportTime(value) {
  if (!value) return '—';
  const date = new Date(/^\d+$/.test(String(value)) ? Number(value) : value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('en-US');
}

function reportFees(fees) {
  return Object.entries(fees || {}).map(([asset, value]) => `${reportMoney(value, asset === 'USDT' ? 2 : 6)} ${asset}`).join(' + ') || '—';
}

export function CompletedProcessTable({
  report, rows, loading, account, onOpenGrid, showAccount, sort, onSort,
}) {
  const isBinance = account?.exchange === 'BINANCE';
  const columnCount = 8 + Number(Boolean(showAccount));
  const { net } = report;
  const heading = (field, label) => onSort ? <TableSortLabel
    active={sort.field === field} direction={sort.field === field ? sort.direction : field === 'net' ? 'desc' : 'asc'}
    onClick={() => onSort(field)}>{label}</TableSortLabel> : label;
  return <>
    <TableContainer sx={{ maxHeight: 560 }}>
        <Table size="small" stickyHeader aria-label="Completed Grids"
          sx={{ minWidth: showAccount ? 1100 : 1000, '& td, & th': { fontVariantNumeric: 'tabular-nums' } }}>
          <TableHead><TableRow>
            {showAccount ? <TableCell>Account</TableCell> : null}
            <TableCell sortDirection={sort?.field === 'symbol' ? sort.direction : false}>{heading('symbol', 'Coin')}</TableCell>
            <TableCell>Completion reason</TableCell>
            <TableCell>Time</TableCell><TableCell align="right">Closing quantity</TableCell>
            <TableCell align="right">Exit, USDT</TableCell>
            <TableCell align="right">Gross, USDT</TableCell><TableCell align="right">Fee</TableCell>
            <TableCell align="right" sortDirection={sort?.field === 'net' ? sort.direction : false}>
              {heading('net', isBinance ? 'NET without funding, USDT' : 'NET, USDT')}
            </TableCell>
          </TableRow></TableHead>
          <TableBody>
            {rows.map((item) => {
              const { row } = item;
              const funding = completedCycleFunding(row);
              const state = completedGridResultStatus(row, row.reportAccount ? row.reportAccount.exchange === 'BINANCE' : isBinance);
              return <TableRow key={item.key} hover>
                {showAccount ? <TableCell>
                  <Typography variant="body2" fontWeight={700}>{row.reportAccount.title}</Typography>
                  <Typography variant="caption" color="text.secondary">{row.reportAccount.exchange} · {row.reportAccount.tradingMode === 'LIVE' ? 'Live' : 'Demo'}</Typography>
                </TableCell> : null}
                <TableCell><Button size="small" sx={{ p: 0, minWidth: 0, fontWeight: 900, whiteSpace: 'nowrap' }}
                  aria-label={`Open report ${item.symbol}, cycle ${cycleNumberWithinLaunch(row) ?? 'unconfirmed'}`}
                  onClick={() => onOpenGrid(row)}>{item.symbol}</Button>
                  <Typography display="block" variant="caption" color="text.secondary">{completedGridStrategyLabel(row)}</Typography>
                </TableCell>
                <TableCell>{gridCloseMethodLabel(row.close_method, row.status)}
                  <Typography display="block" variant="caption" color="text.secondary">Cycle no. {cycleNumberWithinLaunch(row) ?? 'unconfirmed'} · cells {row.completed_cells ?? '—'}</Typography>
                  {row.economicsAsOf ? <Typography display="block" variant="caption" color="text.secondary">Reconciled: {new Date(row.economicsAsOf).toLocaleString()}</Typography> : null}
                  {row.lifebuoy_result?.closing_count > 0 ? <Typography display="block" variant="caption" color="text.secondary">Lifebuoy · closes: {row.lifebuoy_result.closing_count}</Typography> : null}
                  {state ? <Typography display="block" variant="caption" color="warning.main">{state}</Typography> : null}
                </TableCell>
                <TableCell sx={{ whiteSpace: 'nowrap' }}>{reportTime(item.closedAt)}</TableCell>
                <TableCell align="right">{reportMoney(item.quantity, 8)}</TableCell>
                <TableCell align="right">{reportMoney(item.exitPrice, 8)}</TableCell>
                <TableCell align="right">{reportSignedMoney(item.gross)}</TableCell>
                <TableCell align="right">{reportFees(item.fees)}</TableCell>
                <TableCell align="right" sx={{ fontWeight: 900, color: Number(item.net) > 0 ? 'success.main' : Number(item.net) < 0 ? 'error.main' : 'text.primary' }}>{reportSignedMoney(item.net)}
                  {funding ? <>
                    <Typography display="block" variant="caption" color="text.secondary">Funding: {funding.funding == null ? 'Unconfirmed' : `${reportSignedMoney(funding.funding)} USDT`}</Typography>
                    <Typography display="block" variant="caption" color="text.secondary">With funding{funding.estimated ? ' · BNB valuation' : ''}: {funding.total == null ? 'Unconfirmed' : `${reportSignedMoney(funding.total)} USDT`}</Typography>
                  </> : null}
                  {row.economicsAsOf ? <Typography display="block" variant="caption" color="text.secondary">Reconciled: {new Date(row.economicsAsOf).toLocaleString()}</Typography> : null}
                  {row.lifebuoy_result?.closing_count > 0 ? <Typography display="block" variant="caption" color="text.secondary">Including lifebuoy: {row.lifebuoy_result.net_usdt == null ? 'Unconfirmed' : `${reportSignedMoney(row.lifebuoy_result.net_usdt)} USDT`}</Typography> : null}
                </TableCell>
              </TableRow>;
            })}
            {rows.length ? <TableRow sx={{ '& td': { fontWeight: 900, borderTop: '2px solid', borderColor: 'divider', bgcolor: 'action.hover' } }}>
              <TableCell colSpan={columnCount - 3}>Total according to confirmed data</TableCell>
              <TableCell align="right">{reportSignedMoney(report.gross)}</TableCell>
              <TableCell align="right">{reportFees(report.fees)}</TableCell>
              <TableCell align="right">{reportSignedMoney(net)}</TableCell>
            </TableRow> : <TableRow><TableCell colSpan={columnCount} sx={{ textAlign: 'center', color: 'text.secondary', py: 4 }}>
              {loading ? 'Loading history…' : 'There are no records for the selected filters.'}
            </TableCell></TableRow>}
          </TableBody>
        </Table>
      </TableContainer>
  </>;
}

export default function CompletedProcessReport({
  account, gridRows = [], gridLoading, gridError, reloadGrid, onOpenGrid,
}) {
  const [filters, setFilters] = useState(emptyFilters);
  const setFilter = (name, value) => setFilters((previous) => ({ ...previous, [name]: value }));
  const invalidDates = filters.period === 'CUSTOM' && filters.dateFrom && filters.dateTo && filters.dateFrom > filters.dateTo;
  const report = completedProcessRows(gridRows, account?.exchange, filters);
  const { count, tradeCount, missingNet, net, symbols } = report;
  const rows = invalidDates ? [] : report.shown;
  const visibleSymbols = filters.symbol !== 'ALL' && !symbols.includes(filters.symbol) ? [filters.symbol, ...symbols] : symbols;
  const loading = gridLoading;
  const pending = loading || gridError;
  const isBinance = account?.exchange === 'BINANCE';
  return <Card variant="outlined"><CardContent>
    <Stack spacing={1.5}>
      <Box>
        <Typography variant="h6" fontWeight={900}>Completed Grids</Typography>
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
        <Button onClick={() => reloadGrid?.()} disabled={loading}>Refresh</Button>
        <Typography variant="body2" color="text.secondary" sx={{ flexGrow: 1 }}>Shown {rows.length} of {count}</Typography>
        <Typography fontWeight={900} sx={{ whiteSpace: 'nowrap' }}>
          {isBinance ? 'NET at market value' : 'Total NET'} · {reportSignedMoney(invalidDates ? null : net)} USDT
        </Typography>
      </Stack>
      {gridError ? <Alert severity="warning">{gridError}</Alert> : null}
      {invalidDates ? <Alert severity="warning">The From date cannot be later than the To date.</Alert> : null}
      {!invalidDates && (pending || missingNet > 0) ? <Alert severity="info">
        {pending ? 'Some history is still loading or temporarily unavailable. ' : ''}
        {missingNet ? `NET is not yet confirmed for ${missingNet} of ${tradeCount} completed cycles. ` : ''}
        The result is shown based on confirmed data.
      </Alert> : null}
      <CompletedProcessTable report={report} rows={rows} loading={loading}
        account={account} onOpenGrid={onOpenGrid} />
    </Stack>
  </CardContent></Card>;
}
