import { localizedNumberFormat } from '../i18n/format';
import { positionPriceColor, markPriceRelation } from '../features/positions/positionPriceFacts';
import PartialPositionClose from '../features/positions/components/PartialPositionClose';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert, Box, Button, Card, CardContent, Chip, CircularProgress, FormControl, Grid, IconButton, InputLabel, MenuItem, Select, Skeleton, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TableSortLabel, TextField, Tooltip, Typography,
} from '@mui/material';
import RefreshOutlinedIcon from '@mui/icons-material/RefreshOutlined';
import WarningAmberOutlinedIcon from '@mui/icons-material/WarningAmberOutlined';
import { useNavigate } from 'react-router-dom';
import { AccountGate, useAccount } from '../app/AccountContext';
import ConfirmationDialog from '../components/ConfirmationDialog';
import { useGridOperations } from '../features/grid/components/GridOperationsProvider';
import FloatingNotice from '../components/FloatingNotice';
import LiquidationAlarm from '../features/liquidation/components/LiquidationAlarm';
import {
  closedTradesFeeTotals, closedTradesGrossPnlTotal, closedTradesMarketNetTotal,
  closedTradesPnlTotal, filterClosedTrades,
} from '../features/reports/closedTradeFilters';
import { LifebuoyTradeResult, LifebuoyOpenOrderLabel, useLifebuoyHistory } from '../features/grid/components/LifebuoyReports';
import { tradePair, openOrderPair, sellPurchaseBasis } from '../features/grid/lifebuoyReports';
import { readDashboardWorkspace, saveDashboardWorkspace } from '../features/dashboard/dashboardWorkspaceState';
import {
  dashboardRefreshAllowed, dashboardResponseMatches,
  filterOpenOrders, formatOpenOrderCreatedAt, sortOpenOrdersByDistance,
  formatOptionalPositionPrice,
  formatPositionPnl, formatPositionPrice, formatOpenOrderDistance, formatPositionPriceChange,
  isWarningOpenOrderStatus, normalizeOpenOrderStatus, openOrderDirectionCode, openOrderStatusLabel,
  openOrderPurpose, openOrderTargetPrice,
  formatLiquidationDistance, isLiquidationWarning, positionLiquidationDistancePct,
} from '../features/dashboard/dashboardDisplay';

const number = localizedNumberFormat({ maximumFractionDigits: 8 });
const money = localizedNumberFormat({ minimumFractionDigits: 2, maximumFractionDigits: 2 });
// Fits a 1280 px wide window without horizontal scrolling.
const POSITION_COLUMN_WIDTHS = [120, 100, 75, 95, 85, 95, 75, 100, 85, 120, 85, 60, 105];
const TABLE_HEADER_HEIGHT = 48;
const TABLE_ROW_HEIGHT = 44;
const VISIBLE_TABLE_ROWS = 10;
const DASHBOARD_SECTIONS = ['summary', 'positions', 'openOrders', 'closedTrades'];
const DASHBOARD_LOADERS = {
  summary: 'getDashboardSummary',
  positions: 'getDashboardPositions',
  openOrders: 'getDashboardOpenOrders',
  closedTrades: 'getDashboardClosedTrades',
};

function emptyDashboardSections() {
  return Object.fromEntries(DASHBOARD_SECTIONS.map((section) => [
    section, { data: null, loading: true, error: '' },
  ]));
}

function value(raw, suffix = '') {
  const parsed = Number(raw);
  return Number.isFinite(parsed) ? `${number.format(parsed)}${suffix}` : '—';
}

function moneyNumber(raw) {
  const parsed = Number(raw);
  return Number.isFinite(parsed) ? money.format(parsed) : '—';
}

function OrderPurposeChip({ role }) {
  const purpose = openOrderPurpose(role);
  return purpose
    ? <Chip size="small" variant="outlined" color={purpose.color} label={purpose.label} />
    : <Typography variant="body2" color="text.secondary">—</Typography>;
}

function signedPnlValue(raw) {
  if (raw == null || String(raw).trim() === '') return '—';
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) return '—';
  const sign = parsed > 0 ? '+' : parsed < 0 ? '−' : '';
  return `${sign}${money.format(Math.abs(parsed))} USDT`;
}

function signedPnlNumber(raw) {
  const text = signedPnlValue(raw);
  return text.endsWith(' USDT') ? text.slice(0, -5) : text;
}

function feeTotalsText(totals = {}) {
  const entries = Object.entries(totals).filter(([, amount]) => Number.isFinite(Number(amount)));
  return entries.length ? entries.map(([asset, amount]) => `${number.format(Number(amount))} ${asset}`).join(' + ') : '—';
}

function positionDirection(side) {
  if (side === 'Buy') return 'LONG';
  if (side === 'Sell') return 'SHORT';
  return side || '—';
}

function closedPositionDirection(side) {
  if (side === 'Sell') return 'LONG';
  if (side === 'Buy') return 'SHORT';
  return side || '—';
}

function orderDirection(row) {
  const direction = openOrderDirectionCode(row);
  return direction ? `${direction} · ${row.reduceOnly ? 'closing' : 'opening'}` : '—';
}

function InitiatorChip({ initiator }) {
  const view = {
    GRID: { label: 'Grid', color: 'success' },
    NEUTRAL: { label: 'Neutral Grid', color: 'info' },
    SHORT: { label: 'SHORT Grid', color: 'info' },
    EXTERNAL: { label: 'External', color: 'default' },
    UNKNOWN: { label: 'Not defined', color: 'default' },
  }[initiator] || { label: 'Not defined', color: 'default' };
  return <Chip size="small" variant="outlined" color={view.color} label={view.label} title={view.label} />;
}

function EmptyRow({ columns, children }) {
  return <TableRow><TableCell colSpan={columns} align="center" sx={{ py: 4, color: 'text.secondary' }}>{children}</TableCell></TableRow>;
}

function DataTableSkeleton({ columns, columnWidths = null }) {
  return <Card sx={{ overflow: 'hidden' }}>
    <Table size="small" sx={{ tableLayout: columnWidths ? 'fixed' : 'auto', minWidth: columnWidths ? columnWidths.reduce((sum, width) => sum + width, 0) : undefined, '& thead tr': { height: columnWidths ? 80 : TABLE_HEADER_HEIGHT }, '& tbody tr': { height: columnWidths ? 76 : TABLE_ROW_HEIGHT } }}>
      {columnWidths ? <colgroup>{columnWidths.map((width, index) => <col key={index} style={{ width: `${width / columnWidths.reduce((sum, value) => sum + value, 0) * 100}%` }} />)}</colgroup> : null}
      <TableHead><TableRow>{columns.map((column) => <TableCell key={column}><Skeleton width="70%" /></TableCell>)}</TableRow></TableHead>
      <TableBody>{Array.from({ length: 4 }, (_unused, rowIndex) => <TableRow key={rowIndex}>
        {columns.map((column) => <TableCell key={column}><Skeleton /></TableCell>)}
      </TableRow>)}</TableBody>
    </Table>
  </Card>;
}

function DataTable({ title, titleActions = null, summary = null, toolbar = null, columns, rows, render, footer = null, loading = false, error = '', onRetry = null, sortColumn = null, sortDirection = '', onSort = null, columnWidths = null }) {
  return <Stack spacing={toolbar ? 2 : 1}>
    <Stack direction="row" alignItems="center" spacing={2} sx={{ minHeight: 40 }}>
      <Typography variant="h6" fontWeight={900} sx={{ flexShrink: 0 }}>{title}</Typography>
      <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0, gap: .5, visibility: error ? 'visible' : 'hidden' }} aria-hidden={!error}>
        <Tooltip title={error || ''}><Box sx={{ display: 'flex', alignItems: 'center', gap: .5, minWidth: 0, color: 'warning.main' }}>
          <WarningAmberOutlinedIcon fontSize="small" />
          <Typography variant="caption" noWrap sx={{ display: { xs: 'none', md: 'block' } }}>Update not available</Typography>
        </Box></Tooltip>
        {onRetry ? <Tooltip title="Repeat update"><span><IconButton size="small" color="warning" disabled={loading || !error} aria-label="Repeat update" onClick={onRetry}><RefreshOutlinedIcon fontSize="small" /></IconButton></span></Tooltip> : null}
      </Box>
      {titleActions ? <Box sx={{ ml: 'auto !important', minWidth: 0 }}>{titleActions}</Box> : null}
    </Stack>
    {(!loading || rows.length) && (toolbar || summary) ? <Stack direction={{ xs: 'column', md: 'row' }} spacing={1.5} justifyContent="space-between" alignItems={{ xs: 'stretch', md: 'flex-end' }}>
      <Box sx={{ minWidth: 0, flexGrow: 1 }}>{toolbar}</Box>
      {summary ? <Box sx={{ alignSelf: { xs: 'flex-end', md: 'flex-end' }, flexShrink: 0 }}>{summary}</Box> : null}
    </Stack> : null}
    {loading && !rows.length ? <DataTableSkeleton columns={columns} columnWidths={columnWidths} /> : <Card sx={{ overflow: 'hidden' }}>
      <TableContainer
        sx={{
          maxHeight: (columnWidths ? 80 : TABLE_HEADER_HEIGHT) + (columnWidths ? 76 : TABLE_ROW_HEIGHT) * VISIBLE_TABLE_ROWS,
          overflowX: 'auto',
          overflowY: 'auto',
        }}
      >
        <Table
          size="small"
          stickyHeader
          sx={{
            tableLayout: columnWidths ? 'fixed' : 'auto',
            minWidth: columnWidths ? columnWidths.reduce((sum, width) => sum + width, 0) : undefined,
            fontVariantNumeric: columnWidths ? 'tabular-nums' : undefined,
            '& thead tr': { height: columnWidths ? 80 : TABLE_HEADER_HEIGHT },
            '& thead th': columnWidths ? { px: 1, fontSize: 12, lineHeight: '18px', whiteSpace: 'normal', overflowWrap: 'anywhere' } : {},
            '& .MuiTypography-caption': columnWidths ? { fontSize: 11, lineHeight: '16px' } : {},
            '& .MuiChip-root': columnWidths ? { fontSize: 11, maxWidth: '100%' } : {},
            '& .MuiChip-label': columnWidths ? { px: 0.75 } : {},
            '& tbody tr': { height: columnWidths ? 76 : TABLE_ROW_HEIGHT },
            '& tbody td': { py: 0.75, ...(columnWidths ? { px: 1, fontSize: 13, whiteSpace: 'nowrap' } : {}) },
            // Compact columns keep the same outer padding as the other tables.
            ...(columnWidths ? { '& th:first-of-type, & td:first-of-type': { pl: 2 }, '& th:last-of-type, & td:last-of-type': { pr: 2 } } : {}),
          }}
        >{columnWidths ? <colgroup>{columnWidths.map((width, index) => <col key={index} style={{ width: `${width / columnWidths.reduce((sum, value) => sum + value, 0) * 100}%` }} />)}</colgroup> : null}<TableHead><TableRow>{columns.map((column) => <TableCell key={column} sortDirection={column === sortColumn ? sortDirection || false : false}>
          {column === sortColumn ? <TableSortLabel active={Boolean(sortDirection)} direction={sortDirection || 'asc'} onClick={onSort}>{column}</TableSortLabel> : column}
        </TableCell>)}</TableRow></TableHead><TableBody>
        {rows.map(render)}
        {rows.length && footer ? footer : null}
        {!rows.length ? <EmptyRow columns={columns.length}>{error ? "Data not confirmed" : "No data"}</EmptyRow> : null}
      </TableBody></Table></TableContainer>
    </Card>}
  </Stack>;
}

function MetricCard({ label, display, detail = '', loading = false, error = '', displayColor = 'text.primary', hint = '' }) {
  // Cards in a row share one height and the label takes the free space, so values stay on one line however labels wrap.
  return <Card sx={{ height: '100%' }}><CardContent sx={{ height: '100%', display: 'flex', flexDirection: 'column' }}>
    <Typography color="text.secondary" variant="body2" title={hint || undefined} sx={{ flexGrow: 1 }}>{label}</Typography>
    {loading ? <Skeleton width="65%" height={38} sx={{ mt: 0.5 }} />
      : error && display === '—' ? <Typography color="warning.main" variant="body2" sx={{ mt: 1 }}>Failed to load</Typography>
        : <><Typography variant="h5" color={displayColor} sx={{ mt: 1 }}>{display}</Typography>
          {detail ? <Typography variant="caption" color="text.secondary">{detail}</Typography> : null}</>}
    <Typography variant="caption" color="warning.main" aria-hidden={!(error && display !== '—')} sx={{ display: 'block', minHeight: 20, visibility: error && display !== '—' ? 'visible' : 'hidden' }}>Latest data · update not available</Typography>
  </CardContent></Card>;
}

function DashboardSkeleton() {
  return <Stack spacing={3}>
    <Typography variant="h5" fontWeight={900}>Dashboard</Typography>
    <Skeleton variant="rounded" height={48} />
    <Grid container spacing={2}>{Array.from({ length: 4 }, (_unused, index) => <Grid key={index} size={{ xs: 12, sm: 6, lg: 3 }}>
      <Card><CardContent><Skeleton width="55%" /><Skeleton width="70%" height={38} /></CardContent></Card>
    </Grid>)}</Grid>
    <Stack spacing={1}><Typography variant="h6" fontWeight={900}>Positions</Typography><DataTableSkeleton columns={['1', '2', '3', '4', '5', '6']} /></Stack>
  </Stack>;
}

function DashboardWorkspace({ accountId }) {
  const lifebuoyHistory = useLifebuoyHistory([accountId]);
  const { api, account: exchangeAccount } = useAccount();
  const gridOperations = useGridOperations();
  const exchangeName = exchangeAccount?.exchange === 'BINANCE' ? 'Binance' : 'Bybit';
  const navigate = useNavigate();
  const restoredWorkspace = useRef(readDashboardWorkspace(accountId)).current;
  const [sections, setSections] = useState(() => restoredWorkspace.sections || emptyDashboardSections());
  const accountIdRef = useRef(accountId);
  const dashboardRequestIdRef = useRef(Object.fromEntries(DASHBOARD_SECTIONS.map((section) => [section, 0])));
  const dashboardRequestsInFlightRef = useRef(Object.fromEntries(DASHBOARD_SECTIONS.map((section) => [section, 0])));
  accountIdRef.current = accountId;
  const accountsLoading = false;
  const [closedPeriod, setClosedPeriod] = useState(restoredWorkspace.filters.closedPeriod);
  const [closedSymbol, setClosedSymbol] = useState(restoredWorkspace.filters.closedSymbol);
  const [closedDateFrom, setClosedDateFrom] = useState(restoredWorkspace.filters.closedDateFrom);
  const [closedDateTo, setClosedDateTo] = useState(restoredWorkspace.filters.closedDateTo);
  const closedHistoryScope = JSON.stringify([closedPeriod, closedDateFrom, closedDateTo]);
  const closedHistoryScopeRef = useRef(closedHistoryScope);
  const loadedHistoryScopeRef = useRef(closedHistoryScope);
  closedHistoryScopeRef.current = closedHistoryScope;
  const closedHistoryFiltersRef = useRef(null);
  const closedHistoryFilters = useMemo(() => ({ period: closedPeriod, dateFrom: closedDateFrom, dateTo: closedDateTo, nowMs: Date.now() }), [closedPeriod, closedDateFrom, closedDateTo]);
  closedHistoryFiltersRef.current = closedHistoryFilters;
  const [openOrderSymbol, setOpenOrderSymbol] = useState(restoredWorkspace.filters.openOrderSymbol);
  const [openOrderIntent, setOpenOrderIntent] = useState(restoredWorkspace.filters.openOrderIntent);
  const [openOrderStatus, setOpenOrderStatus] = useState(restoredWorkspace.filters.openOrderStatus);
  const [openOrderDistanceSort, setOpenOrderDistanceSort] = useState(restoredWorkspace.filters.openOrderDistanceSort);
  useEffect(() => {
    saveDashboardWorkspace(accountId, sections, {
      closedPeriod, closedSymbol, closedDateFrom, closedDateTo,
      openOrderSymbol, openOrderIntent, openOrderStatus, openOrderDistanceSort,
    });
  }, [accountId, sections, closedPeriod, closedSymbol, closedDateFrom, closedDateTo, openOrderSymbol, openOrderIntent, openOrderStatus, openOrderDistanceSort]);
  const [orderBusy, setOrderBusy] = useState('');
  const [orderCommandId, setOrderCommandId] = useState(null);
  const [orderNotice, setOrderNotice] = useState(null);
  const [cancelCandidate, setCancelCandidate] = useState(null);
  useEffect(() => {
    setCancelCandidate(null); setOrderBusy(''); setOrderCommandId(null); setOrderNotice(null);
  }, [accountId]);
  const dashboardRetryAtRef = useRef(new Map());
  const loadSection = useCallback(async (section, quiet = false, refreshExchange = false) => {
    if (!accountId || accountsLoading) return null;
    const retryKey = `${accountId}:${section}`;
    if (!dashboardRefreshAllowed({
      quiet, inFlight: dashboardRequestsInFlightRef.current[section],
      retryAt: dashboardRetryAtRef.current.get(retryKey) || 0,
    })) return null;
    dashboardRequestsInFlightRef.current[section] += 1;
    const requestedAccountId = accountId;
    const requestedHistoryScope = closedHistoryScopeRef.current;
    const requestId = dashboardRequestIdRef.current[section] + 1;
    dashboardRequestIdRef.current[section] = requestId;
    setSections((current) => ({
      ...current,
      [section]: {
        ...current[section],
        loading: !current[section].data && !current[section].error,
        error: current[section].error,
      },
    }));
    try {
      const snapshot = await api[DASHBOARD_LOADERS[section]](requestedAccountId, section === 'closedTrades' ? {...closedHistoryFiltersRef.current,refreshExchange} : undefined);
      if (section === 'closedTrades' && requestedHistoryScope !== closedHistoryScopeRef.current) return null;
      if (!dashboardResponseMatches({
        requestId,
        latestRequestId: dashboardRequestIdRef.current[section],
        requestedAccountId,
        currentAccountId: accountIdRef.current,
        snapshot,
      })) return null;
      dashboardRetryAtRef.current.delete(retryKey);
      setSections((current) => ({
        ...current,
        [section]: { data: snapshot, loading: false, error: '' },
      }));
      return snapshot;
    } catch (requestError) {
      if (requestError.retryAfterMs > 0) dashboardRetryAtRef.current.set(retryKey, Date.now() + requestError.retryAfterMs);
      if (
        requestId === dashboardRequestIdRef.current[section]
        && requestedAccountId === accountIdRef.current
        && (section !== 'closedTrades' || requestedHistoryScope === closedHistoryScopeRef.current)
      ) setSections((current) => ({
        ...current,
        [section]: { ...current[section], loading: false, error: requestError.message },
      }));
      return null;
    } finally {
      dashboardRequestsInFlightRef.current[section] = Math.max(
        0, dashboardRequestsInFlightRef.current[section] - 1,
      );
      if (
        requestId === dashboardRequestIdRef.current[section]
        && requestedAccountId === accountIdRef.current
        && (section !== 'closedTrades' || requestedHistoryScope === closedHistoryScopeRef.current)
      ) setSections((current) => ({
        ...current,
        [section]: { ...current[section], loading: false },
      }));
    }
  }, [accountId, accountsLoading]);
  const load = useCallback(async (quiet = false, includeHistory = true) => {
    const results = await Promise.all(DASHBOARD_SECTIONS.filter(section => includeHistory || section !== 'closedTrades').map(async (section) => [
      section, await loadSection(section, quiet, section === 'closedTrades' && !quiet),
    ]));
    return Object.fromEntries(results);
  }, [loadSection]);
  useEffect(() => { load(true); }, [load]);
  useEffect(() => {
    if (loadedHistoryScopeRef.current === closedHistoryScope) return;
    loadedHistoryScopeRef.current = closedHistoryScope;
    dashboardRequestIdRef.current.closedTrades += 1;
    setSections(current => ({ ...current, closedTrades: { data: null, loading: true, error: '' } }));
    loadSection('closedTrades');
  }, [closedHistoryScope, loadSection]);
  useEffect(() => {
    if (!accountId || accountsLoading) return undefined;
    const timer = window.setInterval(() => { if (document.visibilityState !== 'hidden') load(true, false); }, 10000);
    const historyTimer = window.setInterval(() => { if (document.visibilityState !== 'hidden') loadSection('closedTrades', true); }, 30000);
    return () => { window.clearInterval(timer); window.clearInterval(historyTimer); };
  }, [accountId, accountsLoading, load, loadSection]);
  useEffect(() => {
    if (!orderBusy || !orderCommandId) return undefined;
    let active = true;
    let timer = null;
    const poll = async () => {
      try {
        const command = await api.getDashboardOrderCancellation(orderCommandId);
        if (!active) return;
        if (command.status === 'ERROR') {
          setOrderNotice({ severity: 'error', text: command.error || 'Failed to cancel the order.' });
          setOrderBusy(''); setOrderCommandId(null);
          return;
        }
        if (command.status === 'DONE') {
          const snapshot = await loadSection('openOrders', true);
          if (!active) return;
          if (snapshot && !(snapshot.openOrders || []).some((row) => row.orderId === orderBusy)) {
            setOrderNotice({ severity: 'success', text: 'The order has been canceled. Exchange data has been updated.' });
            setOrderBusy(''); setOrderCommandId(null);
            return;
          }
        }
        timer = window.setTimeout(poll, 1200);
      } catch (requestError) {
        if (!active) return;
        setOrderNotice({ severity: 'warning', text: `Cancellation is in progress, but status check is temporarily unavailable: ${requestError.message}` });
        timer = window.setTimeout(poll, 2500);
      }
    };
    timer = window.setTimeout(poll, 500);
    return () => { active = false; window.clearTimeout(timer); };
  }, [loadSection, orderBusy, orderCommandId]);

  const summaryData = sections.summary.data;
  const positionsData = sections.positions.data;
  const openOrdersData = sections.openOrders.data;
  const closedTradesData = sections.closedTrades.data;
  const positions = positionsData?.positions || [];
  const openOrders = openOrdersData?.openOrders || [];
  const closedTrades = closedTradesData?.closedTrades || [];
  const historyPending = closedTradesData?.historyStatus === 'LOADING';

  const closedTradeSymbols = useMemo(() => Array.from(new Set(
    [...lifebuoyHistory.rows.map((row) => row.symbol), ...closedTrades.map((row) => String(row?.symbol || '').toUpperCase()).filter(Boolean), ...(closedSymbol !== 'ALL' ? [closedSymbol] : [])],
  )).sort(), [closedTrades, closedSymbol, lifebuoyHistory.rows]);
  const invalidClosedDateRange = closedPeriod === 'CUSTOM'
    && closedDateFrom && closedDateTo && closedDateFrom > closedDateTo;
  const filteredClosedTrades = useMemo(() => invalidClosedDateRange ? [] : filterClosedTrades(
    closedTrades,
    { period: closedPeriod, symbol: closedSymbol, dateFrom: closedDateFrom, dateTo: closedDateTo },
  ), [closedDateFrom, closedDateTo, closedPeriod, closedSymbol, closedTrades, invalidClosedDateRange]);
  const filteredClosedTradesPnl = useMemo(
    () => closedTradesPnlTotal(filteredClosedTrades),
    [filteredClosedTrades],
  );
  const filteredClosedTradesGross = useMemo(
    () => closedTradesGrossPnlTotal(filteredClosedTrades),
    [filteredClosedTrades],
  );
  const filteredClosedTradesFees = useMemo(
    () => closedTradesFeeTotals(filteredClosedTrades),
    [filteredClosedTrades],
  );
  const filteredClosedTradesMarketNet = useMemo(
    () => closedTradesMarketNetTotal(filteredClosedTrades),
    [filteredClosedTrades],
  );
  const todayClosedTradesPnl = useMemo(() => closedTradesPnlTotal(filterClosedTrades(
    closedTrades,
    { period: 'TODAY', symbol: 'ALL' },
  )), [closedTrades]);
  const openOrderSymbols = useMemo(() => Array.from(new Set(
    [
      ...openOrders.map((row) => String(row?.symbol || '').trim().toUpperCase()).filter(Boolean),
      ...(openOrderSymbol !== 'ALL' ? [openOrderSymbol] : []),
    ],
  )).sort(), [openOrders, openOrderSymbol]);
  const openOrderStatuses = useMemo(() => Array.from(new Set(
    [
      ...openOrders.map((row) => normalizeOpenOrderStatus(row?.status)).filter(Boolean),
      ...(openOrderStatus !== 'ALL' ? [openOrderStatus] : []),
    ],
  )).sort((left, right) => openOrderStatusLabel(left).localeCompare(openOrderStatusLabel(right), 'en')), [openOrders, openOrderStatus]);
  const filteredOpenOrders = useMemo(() => sortOpenOrdersByDistance(filterOpenOrders(
    openOrders,
    { symbol: openOrderSymbol, intent: openOrderIntent, status: openOrderStatus },
  ), openOrderDistanceSort), [openOrders, openOrderIntent, openOrderStatus, openOrderSymbol, openOrderDistanceSort]);

  const cancelOpenOrder = async (row) => {
    const requestedAccountId = row.accountId;
    if (!requestedAccountId || requestedAccountId !== accountIdRef.current) return;
    setOrderBusy(row.orderId); setOrderNotice(null);
    try {
      const result = await api.cancelDashboardOrder({
        accountId: requestedAccountId, orderId: row.orderId, symbol: row.symbol,
      });
      if (requestedAccountId !== accountIdRef.current) return;
      setOrderCommandId(result.commandId);
      setOrderNotice({ severity: 'info', text: result.message || 'The command has been accepted.' });
    } catch (requestError) {
      if (requestedAccountId !== accountIdRef.current) return;
      setOrderNotice({ severity: 'error', text: requestError.message });
      setOrderBusy(''); setOrderCommandId(null);
    }
  };
  const confirmCancelOpenOrder = () => {
    const row = cancelCandidate;
    setCancelCandidate(null);
    if (row) cancelOpenOrder(row);
  };

  const account = summaryData?.account;
  const loading = DASHBOARD_SECTIONS.some((section) => sections[section].loading);
  const latestAsOf = DASHBOARD_SECTIONS
    .map((section) => sections[section].data?.asOf)
    .filter(Boolean)
    .sort()
    .at(-1);
  const displayedClosedTradesPnl = !closedTradesData || historyPending ? null : exchangeAccount?.exchange === 'BINANCE'
    ? filteredClosedTradesMarketNet : filteredClosedTradesPnl;
  const closedTradesPnl = displayedClosedTradesPnl == null ? null : Number(displayedClosedTradesPnl);
  const closedTradesPnlColor = !Number.isFinite(closedTradesPnl) || closedTradesPnl === 0
    ? 'text.primary'
    : closedTradesPnl > 0 ? 'success.main' : 'error.main';
  const todayPnl = closedTradesData?.todayPnlUsdt !== undefined ? closedTradesData.todayPnlUsdt : historyPending ? null : todayClosedTradesPnl;
  const todayMarketNet = exchangeAccount?.exchange === 'BINANCE' ? closedTradesData?.todayNetPnlMarketUsdt : todayPnl;
  const todayDisplayPnl = exchangeAccount?.exchange === 'BINANCE' ? todayMarketNet : todayPnl;
  const todayClosedTradesPnlNumber = todayDisplayPnl == null ? null : Number(todayDisplayPnl);
  const todayClosedTradesPnlColor = !Number.isFinite(todayClosedTradesPnlNumber) || todayClosedTradesPnlNumber === 0
    ? 'text.primary'
    : todayClosedTradesPnlNumber > 0 ? 'success.main' : 'error.main';
  return <Stack spacing={3}>
    <Stack direction={{ xs: 'column', sm: 'row' }} justifyContent="space-between" spacing={2}>
      <Box><Typography variant="h5" fontWeight={900}>Dashboard</Typography><Typography variant="body2" color="text.secondary">{exchangeName} · USDT only · {latestAsOf ? `updated ${new Date(latestAsOf).toLocaleString('en-US')}` : 'loaded in blocks'}</Typography></Box>
      <Button startIcon={<RefreshOutlinedIcon />} variant="outlined" disabled={loading} onClick={() => load()}>{loading ? 'Refreshing…' : 'Refresh'}</Button>
    </Stack>
    <FloatingNotice
      notice={orderNotice}
      onClose={() => setOrderNotice(null)}
    />
    <Grid container spacing={2}>
      {[
        ['Equity, USDT', account ? moneyNumber(account.equity) : '—'],
        ['Wallet balance, USDT', account ? moneyNumber(account.walletBalance) : '—'],
        ['Available on exchange, USDT', account?.availableUsdt == null ? 'Unconfirmed' : moneyNumber(account.availableUsdt)],
        ['Running, USDT', account?.inWorkUsdt == null ? 'Unconfirmed' : moneyNumber(account.inWorkUsdt)],
        ...(exchangeAccount?.exchange === 'BINANCE' ? [['BNB balance', account?.bnbBalance == null ? '—' : number.format(Number(account.bnbBalance))]] : []),
        ['Unrealized PnL, USDT', account ? moneyNumber(account.unrealisedPnl) : '—'],
      ].map(([label, display]) => <Grid key={label} size={{ xs: 12, sm: 6, lg: exchangeAccount?.exchange === 'BINANCE' ? 12 / 7 : 2 }}><MetricCard label={label} display={display} displayColor={label === 'BNB balance' && account?.bnbAvailableBalance != null && Number(account.bnbAvailableBalance) <= 0 ? 'warning.main' : 'text.primary'} hint={label === 'BNB balance' ? 'BNB in ​​Binance Futures wallet to pay fees' : ''} loading={sections.summary.loading && !account} error={sections.summary.error} /></Grid>)}
      <Grid size={{ xs: 12, sm: 6, lg: exchangeAccount?.exchange === 'BINANCE' ? 12 / 7 : 2 }}><MetricCard
        label="NET closed today, USDT"
        display={todayDisplayPnl == null || !closedTradesData ? '—' : signedPnlNumber(todayDisplayPnl)}
        displayColor={todayClosedTradesPnlColor}
        hint="NET is calculated based on the closing date. Funding and individual write-offs are shown by date of funds movement. On Bybit, part of the funding is already included in the PnL of closed transactions."
        loading={sections.closedTrades.loading && !closedTradesData}
        error={sections.closedTrades.error}
      /></Grid>
    </Grid>
    <DataTable
      title={!positionsData ? "Positions · count unconfirmed" : <>Positions <Box component="span" sx={{ fontWeight: 400 }}>({positions.length})</Box></>}
      titleActions={<LiquidationAlarm positions={positions} />}
      columns={['Coin', 'Initiator', 'Direction', 'Mark price, USDT', 'Mark vs entry, %', 'Entry price, USDT', 'Stop Loss', 'Take Profit', 'Size', 'Position margin, USDT', 'PnL, USDT', 'Leverage', 'Liquidation, USDT']}
      columnWidths={POSITION_COLUMN_WIDTHS}
      rows={positions}
      loading={sections.positions.loading}
      error={sections.positions.error}
      onRetry={() => loadSection('positions')}
      render={(row) => {
        const liquidationDistance = positionLiquidationDistancePct(row);
        const liquidationWarning = isLiquidationWarning(row);
        return <TableRow key={`${row.symbol}-${row.side}`} sx={liquidationWarning ? {
          '& > td': { boxShadow: (theme) => `inset 0 1px ${theme.palette.error.main}, inset 0 -1px ${theme.palette.error.main}` },
          '& > td:first-of-type': { borderLeft: '1px solid', borderLeftColor: 'error.main' },
          '& > td:last-of-type': { borderRight: '1px solid', borderRightColor: 'error.main' },
        } : undefined}>
        <TableCell><Stack direction="row" spacing={0.5} alignItems="center"><span>{row.symbol}</span><PartialPositionClose trigger="gear" symbol={row.symbol} onDone={() => { loadSection('positions', true); loadSection('openOrders', true); }} /></Stack></TableCell>
        <TableCell><InitiatorChip initiator={row.initiator} /></TableCell>
        <TableCell>{positionDirection(row.side)}</TableCell>
        <TableCell sx={liquidationWarning ? { color: 'error.main', fontWeight: 900 } : { fontWeight: 900 }}>{formatPositionPrice(row.markPrice)}</TableCell>
        <TableCell sx={{ fontWeight: 900, color: positionPriceColor(row.avgPrice, row.markPrice, row.side) }}>{markPriceRelation(row.avgPrice, row.markPrice)}</TableCell>
        <TableCell sx={{ fontWeight: 900 }}>{formatPositionPrice(row.avgPrice)}</TableCell>
        <TableCell>
          <Stack spacing={0}>
            <span>{formatOptionalPositionPrice(row.stopLoss)}</span>
            {Number(row.stopLoss) > 0 ? <Typography variant="caption" color="text.secondary">Market · taker</Typography> : null}
          </Stack>
        </TableCell>
        <TableCell>
          <Stack spacing={0}>
            <span>{formatOptionalPositionPrice(row.takeProfit)}</span>
            {Number(row.takeProfit) > 0 ? <Typography variant="caption" color="text.secondary">{row.takeProfitExecution === 'LIMIT_MAKER' ? 'Limit · maker' : 'Market · taker'}</Typography> : null}
          </Stack>
        </TableCell>
        <TableCell>{value(row.size)}</TableCell>
        <TableCell sx={{ whiteSpace: 'nowrap' }}>
          <Stack spacing={0}>
            <span>{row.marginMode === 'ISOLATED_MARGIN' && Number(row.allocatedMargin) > 0 ? moneyNumber(row.allocatedMargin) : row.marginMode === 'REGULAR_MARGIN' ? 'Cross' : '—'}</span>
            {row.marginMode === 'ISOLATED_MARGIN' ? <Typography variant="caption" color="text.secondary" title={row.allocatedMarginSource === 'BYBIT_POSITION_IM' ? 'Position Margin Isolated' : 'Allocated · Isolated'}>Isolated</Typography> : null}
            {row.marginMode === 'REGULAR_MARGIN' ? <Typography variant="caption" color="text.secondary">There is no separate wallet</Typography> : null}
            {Number(row.initialMargin) > 0 && moneyNumber(row.initialMargin) !== moneyNumber(row.allocatedMargin) ? <Typography variant="caption" color="text.secondary">Requires: {moneyNumber(row.initialMargin)}</Typography> : null}
          </Stack>
        </TableCell>
        <TableCell>{formatPositionPnl(row.unrealisedPnl)}</TableCell>
        <TableCell>{row.leverage || '—'}</TableCell>
        <TableCell sx={{ whiteSpace: 'nowrap', ...(liquidationWarning ? { color: 'error.main', fontWeight: 900 } : {}) }}>
          <Stack spacing={0}>
            <span>{formatOptionalPositionPrice(row.liquidationPrice)}</span>
            <Typography variant="caption" fontWeight={liquidationWarning ? 900 : 400} color={liquidationWarning ? 'error.main' : 'text.secondary'} title="The distance from the Mark Price to the liquidation price specified by the exchange. Red frame for 3% or less.">
              {formatLiquidationDistance(liquidationDistance).replace(/^Distance to liquidation:? /, '')}
            </Typography>
          </Stack>
        </TableCell>
      </TableRow>; }}
    />
    <DataTable
      title="Closed trades"
      loading={sections.closedTrades.loading}
      error={sections.closedTrades.error || closedTradesData?.historyWarning || ''}
      onRetry={() => loadSection('closedTrades', false, true)}
      summary={<Box sx={{ display: 'inline-flex', alignItems: 'baseline', gap: 1, px: 1.5, py: .75, border: '1px solid', borderColor: 'divider', borderRadius: 1.5 }}>
        <Typography variant="body2" color="text.secondary">{exchangeAccount?.exchange === 'BINANCE' ? 'NET of displayed trades at current market valuation' : 'PnL of trades shown'}</Typography>
        <Typography fontWeight={900} color={closedTradesPnlColor}>{signedPnlValue(displayedClosedTradesPnl)}</Typography>
      </Box>}
      toolbar={<Stack spacing={1}>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} useFlexGap flexWrap="wrap" alignItems={{ xs: 'stretch', sm: 'center' }}>
          <FormControl size="small" sx={{ minWidth: 190 }}>
            <InputLabel id="closed-period-label">Period</InputLabel>
            <Select labelId="closed-period-label" value={closedPeriod} label="Period" onChange={(event) => setClosedPeriod(event.target.value)}>
              <MenuItem value="ALL">All loaded history</MenuItem>
              <MenuItem value="TODAY">Today</MenuItem>
              <MenuItem value="24H">Last 24 hours</MenuItem>
              <MenuItem value="7D">Last 7 days</MenuItem>
              <MenuItem value="30D">Last 30 days</MenuItem>
              <MenuItem value="CUSTOM">Select dates</MenuItem>
            </Select>
          </FormControl>
          {closedPeriod === 'CUSTOM' ? <>
            <TextField size="small" type="date" label="From date" value={closedDateFrom} onChange={(event) => setClosedDateFrom(event.target.value)} slotProps={{ inputLabel: { shrink: true }, htmlInput: { max: closedDateTo || undefined } }} />
            <TextField size="small" type="date" label="To date" value={closedDateTo} onChange={(event) => setClosedDateTo(event.target.value)} slotProps={{ inputLabel: { shrink: true }, htmlInput: { min: closedDateFrom || undefined } }} />
          </> : null}
          <FormControl size="small" sx={{ minWidth: 170 }}>
            <InputLabel id="closed-symbol-label">Coin</InputLabel>
            <Select labelId="closed-symbol-label" value={closedSymbol} label="Coin" onChange={(event) => setClosedSymbol(event.target.value)}>
              <MenuItem value="ALL">All coins</MenuItem>
              {closedTradeSymbols.map((symbol) => <MenuItem key={symbol} value={symbol}>{symbol}</MenuItem>)}
            </Select>
          </FormControl>
          {(closedPeriod !== 'TODAY' || closedSymbol !== 'ALL' || closedDateFrom || closedDateTo) ? <Button variant="text" onClick={() => { setClosedPeriod('TODAY'); setClosedSymbol('ALL'); setClosedDateFrom(''); setClosedDateTo(''); }}>Reset</Button> : null}
          <Typography variant="body2" color="text.secondary">Shown {filteredClosedTrades.length} of {closedTrades.length}{historyPending ? (closedPeriod === 'ALL' ? ' · full history is loading, the amount is still incomplete' : ' · trades of the selected period are loaded, the amount is still incomplete') : closedTradesData?.historyStatus === 'REFRESHING' ? ' · history is updated' : ''}</Typography>
        </Stack>
        {exchangeAccount?.exchange === "BYBIT" ? <Typography variant="caption" color="text.secondary">Bybit closures for the selected period, including cells of the still operating Grid. The total of completed Grid takes into account only completed cycles.</Typography> : null}
        {invalidClosedDateRange ? <Alert severity="warning">The From date cannot be later than the To date.</Alert> : null}
      </Stack>}
      columns={exchangeAccount?.exchange === 'BINANCE'
        ? ['Instrument', 'Initiator', 'Direction', 'Quantity', 'Entry', 'Exit', 'Gross PnL, USDT', 'Fee', 'NET at current market valuation, USDT', 'Pair / remaining quantity NET before funding, USDT', 'Closed']
        : ['Instrument', 'Initiator', 'Direction', 'Quantity', 'Entry', 'Exit', 'Gross PnL, USDT', 'Fee', 'NET, USDT', 'Pair / remaining quantity NET before funding, USDT', 'Closed']}
      rows={filteredClosedTrades}
      render={(row) => <TableRow key={row.orderId}><TableCell>{row.symbol}</TableCell><TableCell><InitiatorChip initiator={row.initiator} /></TableCell><TableCell>{closedPositionDirection(row.side)}</TableCell><TableCell>{value(row.quantity)}</TableCell><TableCell>{formatPositionPrice(row.entryPrice)}</TableCell><TableCell>{value(row.exitPrice)}</TableCell><TableCell>{formatPositionPnl(row.grossPnlUsdt)}</TableCell><TableCell>{feeTotalsText(row.feeByAsset)}</TableCell><TableCell>{formatPositionPnl(exchangeAccount?.exchange === 'BINANCE' ? row.netPnlMarketUsdt : row.closedPnl)}</TableCell><TableCell><LifebuoyTradeResult pair={row.gridPair || tradePair(lifebuoyHistory.rows, accountId, row)} /></TableCell><TableCell>{row.closedAt ? new Date(Number(row.closedAt)).toLocaleString('en-US') : '—'}</TableCell></TableRow>}
      footer={<TableRow sx={{ '& td': { fontWeight: 900, borderTop: '2px solid', borderColor: 'divider', backgroundColor: 'action.hover' } }}>
        <TableCell colSpan={6}>Total for shown trades</TableCell>
        <TableCell>{signedPnlValue(filteredClosedTradesGross)}</TableCell>
        <TableCell>{feeTotalsText(filteredClosedTradesFees)}</TableCell>
        <TableCell>{signedPnlValue(exchangeAccount?.exchange === 'BINANCE' ? filteredClosedTradesMarketNet : displayedClosedTradesPnl)}</TableCell>
        <TableCell>The result of the pairs is in the grid</TableCell><TableCell />
      </TableRow>}
    />
    <DataTable
      title="Open orders"
      sortColumn="Distance to the order price"
      sortDirection={openOrderDistanceSort}
      onSort={() => setOpenOrderDistanceSort((current) => current === 'asc' ? 'desc' : 'asc')}
      loading={sections.openOrders.loading}
      error={sections.openOrders.error}
      onRetry={() => loadSection('openOrders')}
      summary={<Typography variant="caption" color="text.secondary">The distance shows the market movement to the order price, not the time to execution.</Typography>}
      toolbar={<Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} useFlexGap flexWrap="wrap" alignItems={{ xs: 'stretch', sm: 'center' }}>
        <FormControl size="small" sx={{ minWidth: 170 }}>
          <InputLabel id="open-order-symbol-label">Coin</InputLabel>
          <Select labelId="open-order-symbol-label" value={openOrderSymbol} label="Coin" onChange={(event) => setOpenOrderSymbol(event.target.value)}>
            <MenuItem value="ALL">All coins</MenuItem>
            {openOrderSymbols.map((symbol) => <MenuItem key={symbol} value={symbol}>{symbol}</MenuItem>)}
          </Select>
        </FormControl>
        <FormControl size="small" sx={{ minWidth: 210 }}>
          <InputLabel id="open-order-intent-label">Opening/closing</InputLabel>
          <Select labelId="open-order-intent-label" value={openOrderIntent} label="Opening/closing" onChange={(event) => setOpenOrderIntent(event.target.value)}>
            <MenuItem value="ALL">All orders</MenuItem>
            <MenuItem value="OPEN">Opening a position</MenuItem>
            <MenuItem value="CLOSE">Closing a position</MenuItem>
          </Select>
        </FormControl>
        <FormControl size="small" sx={{ minWidth: 190 }}>
          <InputLabel id="open-order-status-label">Status</InputLabel>
          <Select labelId="open-order-status-label" value={openOrderStatus} label="Status" onChange={(event) => setOpenOrderStatus(event.target.value)}>
            <MenuItem value="ALL">All statuses</MenuItem>
            {openOrderStatuses.map((status) => <MenuItem key={status} value={status}>{openOrderStatusLabel(status)}</MenuItem>)}
          </Select>
        </FormControl>
        {(openOrderSymbol !== 'ALL' || openOrderIntent !== 'ALL' || openOrderStatus !== 'ALL') ? <Button variant="text" onClick={() => { setOpenOrderSymbol('ALL'); setOpenOrderIntent('ALL'); setOpenOrderStatus('ALL'); }}>Reset</Button> : null}
        <Typography variant="body2" color="text.secondary">Shown {filteredOpenOrders.length} of {openOrders.length}</Typography>
      </Stack>}
      columns={['Instrument', 'Initiator', 'Purpose', 'Type', 'Purchase price, USDT', 'Order price, USDT', 'Market now, USDT', 'Distance to the order price', 'Quantity', 'Status', 'Created', 'Actions']}
      rows={filteredOpenOrders}
      render={(row) => {
        const warning = isWarningOpenOrderStatus(row.status);
        const targetPrice = openOrderTargetPrice(row);
        const rescuePair = openOrderPair(lifebuoyHistory.rows, accountId, row);
        const purchase = sellPurchaseBasis(row, rescuePair, positions);
        return <TableRow
          key={row.orderId}
          sx={warning ? {
            '& > td': {
              boxShadow: (theme) => `inset 0 0.5px ${theme.palette.warning.main}, inset 0 -0.5px ${theme.palette.warning.main}`,
            },
            '& > td:first-of-type': {
              borderLeft: '0.5px solid', borderLeftColor: 'warning.main',
            },
            '& > td:last-of-type': {
              borderRight: '0.5px solid', borderRightColor: 'warning.main',
            },
          } : undefined}
        >
          <TableCell>{['GRID_PROTECTION', 'GRID_ORDER', 'NEUTRAL_GRID'].includes(row.management) ? <Button
            size="small"
            variant="text"
            aria-label={`Manage ${row.symbol}`}
            sx={{ minWidth: 0, p: 0, fontWeight: 'inherit', textTransform: 'none' }}
            onClick={() => navigate('/grid')}
          >{row.symbol}</Button> : row.symbol}</TableCell>
          <TableCell>{rescuePair
            ? <LifebuoyOpenOrderLabel pair={rescuePair} side={row.side} />
            : <InitiatorChip initiator={row.initiator} />}</TableCell>
          <TableCell>{rescuePair
            ? <Chip size="small" variant="outlined" color="info" label={row.side === 'Buy' ? 'Pair BUY' : 'Pair SELL'} />
            : <OrderPurposeChip role={row.strategyOrderRole} />}</TableCell>
          <TableCell>{row.orderType}</TableCell>
          <TableCell>{purchase ? <><Typography variant="body2" sx={{ whiteSpace: 'nowrap' }}>{formatOptionalPositionPrice(purchase.price)}</Typography><Typography variant="caption" color="text.secondary">{purchase.label}</Typography></> : '—'}</TableCell>
          <TableCell>{formatOptionalPositionPrice(targetPrice)}</TableCell>
          <TableCell>{formatOptionalPositionPrice(row.currentPrice)}</TableCell>
          <TableCell>{formatOpenOrderDistance(targetPrice, row.currentPrice)}</TableCell>
          <TableCell>{value(row.quantity)}</TableCell>
          <TableCell sx={{ color: 'text.primary' }} title={`Exchange: ${row.status || '—'}`}>{openOrderStatusLabel(row.status)}</TableCell>
          <TableCell>{formatOpenOrderCreatedAt(row.createdAt).split(', ').map((part) => <Typography key={part} variant="body2" sx={{ whiteSpace: 'nowrap' }}>{part}</Typography>)}</TableCell>
          <TableCell sx={{ whiteSpace: 'nowrap' }}>
            {row.management === 'PARTIAL_CLOSE' ? <PartialPositionClose symbol={row.symbol} onDone={() => { loadSection('positions', true); loadSection('openOrders', true); }} />
              : row.management === 'NEUTRAL_GRID' ? <Button size="small" onClick={() => navigate('/grid')}>Open Grid</Button>
              : row.management === 'GRID_PROTECTION' ? <Button size="small" onClick={() => navigate('/grid')}>Manage protection</Button> :
              <Button size="small" color="warning" disabled={Boolean(orderBusy) || (row.management === 'GRID_ORDER' && gridOperations.blocked(accountId))} onClick={() => setCancelCandidate({ ...row, accountId })}>
                {orderBusy === row.orderId ? 'Canceling…' : row.management === 'GRID_ORDER' ? 'Remove Grid' : 'Cancel'}
              </Button>}
          </TableCell>
        </TableRow>;
      }}
    />
    <ConfirmationDialog
      open={Boolean(cancelCandidate)}
      title={cancelCandidate?.management === 'GRID_ORDER' ? `Remove Grid ${cancelCandidate?.symbol}` : `Cancel order ${cancelCandidate?.symbol || ''}`}
      description={cancelCandidate?.management === 'GRID_ORDER'
        ? 'CoinHelm will stop Grid for this coin only and cancel all of its active BUY/SELL cell orders.'
        : 'CoinHelm will send a command to the exchange to cancel only this order.'}
      details={cancelCandidate ? [
        `${orderDirection(cancelCandidate)} · ${cancelCandidate.orderType} · ${formatOptionalPositionPrice(openOrderTargetPrice(cancelCandidate))} USDT · quantity ${value(cancelCandidate.quantity)}.`,
        cancelCandidate.management === 'GRID_ORDER'
          ? 'The open position will remain with the current TP/SL.'
          : 'The already executed part, if any, will remain in position.',
      ] : []}
      confirmLabel={cancelCandidate?.management === 'GRID_ORDER' ? 'Remove Grid' : 'Cancel order'}
      confirmColor="error"
      onCancel={() => setCancelCandidate(null)}
      confirmDisabled={cancelCandidate?.management === 'GRID_ORDER' && gridOperations.blocked(cancelCandidate.accountId)}
      onConfirm={confirmCancelOpenOrder}
    />
  </Stack>;
}

export default function DashboardPage() {
  return <AccountGate positions>{(account) => <DashboardWorkspace key={account.id} accountId={account.id} />}</AccountGate>;
}
