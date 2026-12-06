import { useEffect, useRef } from 'react';
import {
  Accordion, AccordionDetails, AccordionSummary, Alert, Box, Chip, Dialog, DialogActions, DialogContent, DialogTitle,
  Button, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow,
  Typography,
} from '@mui/material';
import ExpandMoreRoundedIcon from '@mui/icons-material/ExpandMoreRounded';
import { LifebuoyReports, useLifebuoyHistory } from './LifebuoyReports';
import { gridSellStrategyLabel } from '../gridSellStrategy';
import { gridCloseMethodLabel } from '../gridStatus';
import { configuredCycleProgress, cycleNumberWithinLaunch } from '../gridCyclePolicy';
import { cycleEntryPriceChange, cycleFeeTotalsText, formatCycleDuration, signedCycleMoney, completedGridResultStatus, cycleReportRefreshing, completedCycleFunding } from '../gridCycleReport';
import { restorationStatusLabel } from '../gridRestoration';

const number = (value, digits = 8) => value == null || value === '' || !Number.isFinite(Number(value))
  ? '—' : Number(value).toLocaleString('en-US', { maximumFractionDigits: digits });
const time = (value) => {
  if (!value) return '—';
  const date = new Date(/^\d+$/.test(String(value)) ? Number(value) : value);
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('en-US');
};
const percent = (value) => value == null ? '—' : `${number(Number(value) * 100, 6)} %`;
const Fact = ({ label, value }) => <Box sx={{ minWidth: 0 }}><Typography variant="caption" color="text.secondary">{label}</Typography><Typography sx={{ overflowWrap: 'anywhere' }} fontWeight={700}>{value ?? '—'}</Typography></Box>;
const ReportSection = ({ title, subtitle, children }) => <Accordion disableGutters elevation={0}
  sx={{ border: '1px solid', borderColor: 'divider', borderRadius: '12px !important', '&:before': { display: 'none' }, bgcolor: 'transparent' }}>
  <AccordionSummary expandIcon={<ExpandMoreRoundedIcon />} sx={{ px: 2, minHeight: 64 }}>
    <Box><Typography fontWeight={800}>{title}</Typography>{subtitle ? <Typography variant="caption" color="text.secondary">{subtitle}</Typography> : null}</Box>
  </AccordionSummary>
  <AccordionDetails sx={{ px: 2, pb: 2.5 }}>{children}</AccordionDetails>
</Accordion>;
const resultColor = value => value == null ? 'text.secondary' : Number(value) < 0 ? 'error.main' : Number(value) > 0 ? 'success.main' : 'text.primary';
const ROLE = { ENTRY: 'Entry', CELL_BUY: 'BUY cell', CELL_SELL: 'SELL cell', FINAL_CLOSE: 'Final close' };

export default function GridCycleReport({ open, onClose, onRefresh, loading, error, report }) {
  const cycle = report?.cycle || {};
  const isNeutral = cycle.grid_type === 'NEUTRAL';
  const isShort = cycle.grid_type === 'SHORT';
  const signedGrid = isNeutral || isShort;
  const lifebuoyHistory = useLifebuoyHistory(!signedGrid && report?.reportAccountId ? [report.reportAccountId] : [], open);
  const isBinance = String(cycle.exchange || '').toUpperCase() === 'BINANCE';
  const plan = report?.plan || {};
  const cycleNumber = cycleNumberWithinLaunch(cycle, plan);
  const refreshing = cycleReportRefreshing(cycle);
  const refreshRef = useRef(onRefresh);
  refreshRef.current = onRefresh;
  const canRefresh = Boolean(onRefresh);
  useEffect(() => {
    if (!open || loading || error || !refreshing || !canRefresh) return undefined;
    const timer = window.setTimeout(() => refreshRef.current?.(), 2000);
    return () => window.clearTimeout(timer);
  }, [open, loading, error, refreshing, report, canRefresh]);
  const lower = Number(plan.lower_price);
  const upper = Number(plan.upper_price);
  const rangePercent = plan.lower_price != null && plan.upper_price != null && lower > 0 && upper >= lower
    ? `${number((upper - lower) / lower * 100, 6)} %` : '—';
  const orders = report?.orders || [];
  const filled = orders.filter((order) => order.status?.startsWith('FILLED'));
  const finalOrder = orders.find((order) => order.role === 'FINAL_CLOSE' && order.exchange_order_id === cycle.final_close_order_id && order.status?.startsWith('FILLED'));
  const total = isBinance ? cycle.net_pnl_market_usdt : cycle.net_pnl_usdt;
  const funding = completedCycleFunding(cycle);
  const feeText = signedGrid && cycle.fee_by_asset == null ? '—' : cycleFeeTotalsText(cycle.fee_by_asset, number);
  const lots = report?.lot_accounting;
  const lotsAvailable = lots && lots.status !== 'UNCONFIRMED';
  const entryChange = cycleEntryPriceChange(report || {});
  const liquidated = cycle.close_method === 'LIQUIDATION' || cycle.status === 'LIQUIDATED';
  const signedPrice = (value, digits = 8) => value == null ? '—' : `${value > 0 ? '+' : ''}${number(value, digits)}`;
  const summaryFees = Object.entries(cycle.fee_by_asset || {}).map(([asset, value]) => `${number(value, asset === 'USDT' ? 2 : 8)} ${asset}`).join(' + ') || 'Unconfirmed';
  const basis = isBinance ? 'Trading fees are included. Funding and separate charges are excluded; BNB is valued at the report reconciliation price.' : signedGrid ? "Confirmed executions, fees and funding during the Grid's operation." : 'Confirmed Bybit closing fills after trading fees, including funding allocated by the exchange.';
  return <Dialog open={open} onClose={onClose} fullWidth maxWidth="lg" slotProps={{ paper: { sx: { borderRadius: 3, maxHeight: 'calc(100% - 32px)', m: 2 } } }}>
    <DialogTitle>Grid report · {cycle.symbol || ''}{cycle.cycle_number != null ? ` · cycle no. ${cycleNumber ?? 'unconfirmed'}` : ''}</DialogTitle>
    <DialogContent dividers sx={{ p: { xs: 2, md: 3 } }}>
      {loading ? <Typography>Loading cycle details...</Typography> : null}
      {error ? <Alert severity="error">{error}</Alert> : null}
      {report && !loading && !error ? <Stack spacing={3}>
        <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap">
          <Chip label={gridCloseMethodLabel(cycle.close_method, cycle.status)} />
          {signedGrid ? <Chip variant="outlined" label={isShort ? 'SHORT Grid' : 'Neutral Grid'} /> : null}
          <Chip variant="outlined" label={`${cycle.exchange || 'Exchange not specified'} · ${cycle.trading_mode || 'Mode not specified'}`} />
          <Chip variant="outlined" label={`${cycle.neutral_inventory_policy === 'NEUTRAL_NET_PAIRS_V1' ? 'Full cell volumes closed' : signedGrid ? 'Completed pairs' : 'Completed cells'}: ${cycle.completed_cells ?? '—'}`} />
        </Stack>
        <Box component="section" aria-label="Overall result of the cycle" sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5, overflow: 'hidden' }}>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1.5fr 1fr 1fr' } }}>
            <Box sx={{ p: 2.5, bgcolor: 'action.hover' }}>
              <Typography variant="body2" color="text.secondary" fontWeight={700}>{isBinance ? 'Trading NET · excluding funding' : 'Total cycle NET'}</Typography>
              <Typography sx={{ fontSize: { xs: 30, md: 36 }, lineHeight: 1.3, fontWeight: 900, color: resultColor(total), mt: .5, fontVariantNumeric: 'tabular-nums' }}>{total == null ? refreshing ? 'Reconciling history…' : 'Unconfirmed' : signedCycleMoney(total)}</Typography>
              <Typography variant="caption" color="text.secondary">{cycle.lifebuoy_result?.closing_count > 0 ? 'Including lifebuoy' : 'All confirmed cycle closures'}</Typography>
            </Box>
            <Box sx={{ p: 2.5 }}><Fact label="Total cycle Gross" value={signedCycleMoney(cycle.gross_pnl_usdt)} /><Typography variant="caption" color="text.secondary">Before trading fees</Typography></Box>
            <Box sx={{ p: 2.5 }}><Fact label="Total cycle fees" value={summaryFees} /><Typography variant="caption" color="text.secondary">Actual exchange fees</Typography></Box>
          </Box>
          {funding ? <Box sx={{ px: 2.5, py: 1.5, borderTop: '1px solid', borderColor: 'divider' }}>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={3}>
              <Fact label="Cycle funding" value={funding.funding == null ? 'Unconfirmed' : signedCycleMoney(funding.funding)} />
              <Fact label={`Result with funding${funding.estimated ? ' · BNB market valuation' : ''}`} value={funding.total == null ? 'Unconfirmed' : signedCycleMoney(funding.total)} />
            </Stack>
            {funding.estimated ? <Typography variant="caption" color="text.secondary">BNB/USDT for fee estimation: {funding.bnbMark == null ? 'unconfirmed' : number(funding.bnbMark)}. The reconciliation-time estimate can differ from exchange position PnL; the historical fee equivalent is unconfirmed.</Typography> : null}
          </Box> : null}
          <Typography variant="caption" color="text.secondary" component="p" sx={{ m: 0, px: 2.5, py: 1.5, borderTop: '1px solid', borderColor: 'divider' }}>{basis}</Typography>
        </Box>
        {(refreshing || total == null) && <Alert severity={refreshing ? 'info' : 'warning'}>{completedGridResultStatus(cycle, isBinance)}{refreshing ? ' The report will update automatically.' : ''}</Alert>}
        <Typography variant="caption" color="text.secondary">Cycles are numbered within a single run for each coin. A manual restart resets the cycle count.{cycleNumber == null ? ' The start of the count was not saved for this older record.' : ''}</Typography>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(3,minmax(0,1fr))' }, gap: 2 }}>
          <Fact label="Start of the cycle" value={time(cycle.started_at)} />
          <Fact label="Completion" value={time(cycle.stopped_at)} />
          <Fact label="Running time" value={formatCycleDuration(cycle.started_at, cycle.stopped_at)} />
        </Box>
        {!signedGrid ? <Box component="section" aria-label="Composition of the result">
          <Typography fontWeight={900} sx={{ mb: 1 }}>What does NET consist of?</Typography>
          <Stack divider={<Box sx={{ borderBottom: '1px solid', borderColor: 'divider' }} />}>
            {[
              ['Regular Grid closures', cycle.grid_profit_confirmed === false ? null : cycle.grid_profit_usdt],
              ...(cycle.lifebuoy_result?.closing_count > 0 ? [[`Lifebuoy · ${cycle.lifebuoy_result.closing_count} closes`, cycle.lifebuoy_result.net_usdt]] : []),
              [gridCloseMethodLabel(cycle.close_method, cycle.status) + ' · final closing', isBinance ? cycle.final_close_net_market_usdt : cycle.final_close_pnl_usdt],
            ].map(([label, value]) => <Stack key={label} direction="row" justifyContent="space-between" alignItems="baseline" spacing={2} sx={{ py: 1.25 }}>
              <Typography variant="body2">{label}</Typography><Typography fontWeight={800} color={resultColor(value)} sx={{ whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>{value == null ? 'Unconfirmed' : signedCycleMoney(value)}</Typography>
            </Stack>)}
          </Stack>
          <Typography variant="caption" color="text.secondary">These are components of the exchange result. NET calculated separately for BUY → SELL pairs is shown in the details and is not added to the total again.</Typography>
        </Box> : <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', sm: 'repeat(3,minmax(0,1fr))' }, gap: 2 }}>
          {!funding ? <>
            <Fact label="Funding during operation" value={signedCycleMoney(cycle.funding_usdt)} />
            <Fact label="Total including funding" value={signedCycleMoney(cycle.full_cycle_net_usdt)} />
          </> : null}
          <Fact label="Final closing quantity" value={number(finalOrder?.quantity ?? cycle.final_close_quantity)} />
        </Box>}
        {cycle.close_explanation ? <Alert severity="warning">{cycle.close_explanation}</Alert> : null}
        {signedGrid && cycle.history_warning ? <Alert severity="info">{cycle.history_warning}</Alert> : null}
        {signedGrid && cycle.liquidation_native_closed_pnl_usdt != null ? <Alert severity="warning">Exchange PnL for the liquidation close: {signedCycleMoney(cycle.liquidation_native_closed_pnl_usdt)}. Shown separately from the full Grid result.</Alert> : null}
        {!signedGrid && <ReportSection title="Lifebuoy" subtitle={`${cycle.lifebuoy_result?.closing_count ?? '—'} confirmed closures · all pairs and their results`}><LifebuoyReports compact history={lifebuoyHistory} filters={{ runId: cycle.run_id, symbol: cycle.symbol, cycleNumber: cycle.cycle_number, cycleGeneration: plan.cycle_generation }} title="Lifebuoy · pairs in this cycle" /></ReportSection>}
        <ReportSection title="Entry and closing prices" subtitle="First entry, actual exit and price movement">
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2,minmax(0,1fr))', md: 'repeat(4,minmax(0,1fr))' }, gap: 2 }}>
            <Fact label={isNeutral ? 'Grid center' : 'Grid first entry price'} value={entryChange.entryPrice == null ? '—' : `${number(entryChange.entryPrice)} USDT`} />
            <Fact label={liquidated ? "Liquidation execution price" : "Closing fill price"} value={entryChange.closePrice == null ? '—' : `${number(entryChange.closePrice)} USDT`} />
            <Fact label={isNeutral ? 'Price change from center' : 'Price change from first entry'} value={entryChange.change == null ? '—' : `${signedPrice(entryChange.change)} USDT`} />
            <Fact label={liquidated ? "Deviation when closing by liquidation" : "Price deviation at close"} value={entryChange.changePct == null ? '—' : `${signedPrice(entryChange.changePct, 4)} %`} />
          </Box>
          <Typography variant="caption" color="text.secondary">{isNeutral ? 'The base is the saved center of the neutral grid. ' : 'The base is the fixed price of the first entry of the current Grid cycle, as in a working card, and not the average price of the position. '}{liquidated ? 'The percentage uses the closing fill price. This is not the Mark Price that triggered liquidation. When Bybit’s liquidation engine takes over a position, its fill price may be the bankruptcy price.' : 'The percentage is calculated based on the final closing execution price.'}</Typography>
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(3,minmax(0,1fr))' }, gap: 2, mt: 2 }}>
            <Fact label="Final closing quantity" value={number(finalOrder?.quantity ?? cycle.final_close_quantity)} />
            <Fact label="Final closing price" value={number(finalOrder?.price ?? cycle.final_close_price)} />
            <Fact label="BUY orders / filled" value={`${orders.filter(order => order.role === 'CELL_BUY').length} / ${filled.filter(order => order.role === 'CELL_BUY').length}`} />
            <Fact label="SELL orders / filled" value={`${orders.filter(order => order.role === 'CELL_SELL').length} / ${filled.filter(order => order.role === 'CELL_SELL').length}`} />
            <Fact label="Fees · exact amounts" value={feeText} />
          </Box>
        </ReportSection>
        {!signedGrid && <ReportSection title="Regular Grid pairs BUY → SELL" subtitle="Actual cell purchases and sales · Lifebuoy pairs separately">
          {lotsAvailable ? <>
            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2,minmax(0,1fr))', md: 'repeat(4,minmax(0,1fr))' }, gap: 2 }}>
              <Fact label="Grid-pair Gross" value={signedCycleMoney(lots.gridPairsGrossUsdt)} />
              <Fact label="Grid pair fees" value={cycleFeeTotalsText(lots.gridPairsFeesByAsset, number)} />
              <Fact label="Grid-pair NET at current market valuation" value={signedCycleMoney(lots.gridPairsNetMarketUsdt)} />
              <Fact label="All cycle fees" value={cycleFeeTotalsText(lots.allCycleFeesByAsset, number)} />
            </Box>
            <Typography variant="caption" color="text.secondary">Separate accounting of actual buys and sells. Final TP/SL and manual closes are excluded from Grid pair profits. These figures may differ from exchange PnL based on the average position price. Funding is shown separately; missing funding is never treated as zero.</Typography>
            {lots.pairs?.length > 0 && <TableContainer sx={{ mt: 2, maxHeight: 400 }}><Table size="small" stickyHeader aria-label="Regular Grid pairs"><TableHead><TableRow>
              {['Pair', 'Buy', 'Sell', 'Quantity', 'BUY price', 'SELL price', 'Gross, USDT', 'Fees', 'Pair NET before funding'].map(label => <TableCell key={label}>{label}</TableCell>)}
            </TableRow></TableHead><TableBody>{lots.pairs.map((pair, index) => <TableRow key={pair.orderId}>
              <TableCell>{index + 1}</TableCell><TableCell>{time(pair.openedAtMs)}</TableCell><TableCell>{time(pair.closedAtMs)}</TableCell><TableCell>{number(pair.quantity)}</TableCell><TableCell>{number(pair.buyPrice)}</TableCell><TableCell>{number(pair.sellPrice)}</TableCell><TableCell>{signedCycleMoney(pair.grossUsdt)}</TableCell><TableCell>{cycleFeeTotalsText(pair.feeByAsset, number)}</TableCell><TableCell>{pair.netMarketUsdt == null ? 'Unconfirmed' : signedCycleMoney(pair.netMarketUsdt)}</TableCell>
            </TableRow>)}</TableBody></Table></TableContainer>}
            <Typography variant="caption" color="text.secondary">Upper initial SELL orders use their allocated share of the actual first entry. Partial fills are grouped by sale. Lifebuoy sales and the final close are excluded from this table.</Typography>
            {lots.status === 'MISMATCH' ? <Alert severity="warning" sx={{ mt: 1 }}>A reconciliation discrepancy has been detected: the overall result of the cycle for the new accounting has not been confirmed.</Alert> : null}
          </> : <Alert severity="info">{lots?.error || 'Inventory-lot accounting for this cycle is not yet confirmed.'}</Alert>}
        </ReportSection>}
        {report.restorations?.length > 0 && <ReportSection title="Recoveries in the original cycle" subtitle={`${report.restorations.length} operations`}>
          <Typography variant="body2" color="text.secondary">The first entry and accounting start are preserved. Canceled pairs and quantities transferred to ordinary SELL orders remain in history. Margin is invested capital; Lifebuoy pair NET is not added again to the exchange result.</Typography>
          {report.restorations.map(item => <Box key={item.id} sx={{ mt: 2, p: 1.5, border: '1px solid', borderColor: 'divider', borderRadius: 1 }}>
            <Typography fontWeight={800}>{time(item.created_at)} · {restorationStatusLabel(item.status)}</Typography>
            <Typography variant="body2">{item.message}</Typography>
            <Typography variant="body2">Center {number(item.proof?.beforePlan?.center_price)} → {number(item.proof?.quote?.center)} · cell {number(item.proof?.beforePlan?.quantity_per_cell)} → {number(item.config.quantity)} · BUY {item.config.buyCells} / SELL {item.config.sellCells} · step {item.config.stepPct}% under TP {number(item.proof?.quote?.tpReserveQuantity)}</Typography>
            <Typography variant="body2">Margin top-up: {item.margin_confirmed ? `${number(item.proof?.quote?.marginUsdt)} USDT confirmed` : 'Unconfirmed / not performed'} additional capital limit: {number(item.config.maxCapitalUsdt)} USDT</Typography>
            {item.proof?.cancellations?.length > 0 && <Table size="small"><TableHead><TableRow><TableCell>Order to cancel</TableCell><TableCell>Price</TableCell><TableCell>Filled</TableCell><TableCell>Status</TableCell></TableRow></TableHead><TableBody>{item.proof.cancellations.map(o => <TableRow key={o.nativeOrderId}><TableCell>{o.side}{o.pairId ? ` · pair #${o.pairId.slice(0, 8)}` : ''}</TableCell><TableCell>{number(o.price)}</TableCell><TableCell>{number(o.executedQuantity)}</TableCell><TableCell>{o.nativeStatus || o.status}</TableCell></TableRow>)}</TableBody></Table>}
            {(item.events || []).map((e, index) => <Typography key={index} variant="caption" display="block">{time(e.atMs)} · {restorationStatusLabel(e.status)} · {e.message}</Typography>)}
          </Box>)}
        </ReportSection>}
        <ReportSection title="Grid parameters" subtitle="Saved settings at the end of the cycle">
          {!report.plan_available ? <Alert severity="info" sx={{ mb: 2 }}>The parameters of this old cycle were not saved before the restart. The values ​​of the new grid are not inserted here.</Alert> : null}
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'repeat(2,minmax(0,1fr))', md: 'repeat(4,minmax(0,1fr))' }, gap: 2 }}>
            {!signedGrid && <Fact label="SELL strategy" value={gridSellStrategyLabel(plan.sell_strategy)} />}
            {plan.geometry_parameters ? <>
              <Fact label="BUY at the start" value={number(plan.geometry_parameters.buyCells, 0)} />
              <Fact label="SELL at the start · TP separately" value={number(plan.geometry_parameters.sellCells, 0)} />
              <Fact label="Specified step" value={`${number(plan.geometry_parameters.stepPct)}%`} />
              <Fact label={plan.geometry_parameters.tpReferencePolicy === "LAST_CLOSING_ORDER_V1" ? "TP from last SELL" : "Overall TP from entry"} value={`${number(plan.geometry_parameters.takeProfitPct ?? (plan.geometry_parameters.tpReferencePolicy === "LAST_CLOSING_ORDER_V1" ? 0.5 : null))}%${plan.geometry_parameters.takeProfitPct == null && plan.geometry_parameters.tpReferencePolicy === "LAST_CLOSING_ORDER_V1" ? " · automatically" : ""}`} />
            </> : <Fact label="Cells in plan" value={number(plan.grid_count, 0)} />}
            <Fact label="Lower limit" value={number(plan.lower_price)} />
            <Fact label="Upper limit" value={number(plan.upper_price)} />
            <Fact label="Range width from lower limit" value={rangePercent} />
            <Fact label="Center" value={number(plan.center_price)} />
            <Fact label="Cell spacing" value={plan.step_pct == null ? '—' : `${number(plan.step_pct, 6)} %`} />
            <Fact label="Capital allocated" value={plan.investment_usdt == null ? '—' : `${number(plan.investment_usdt)} USDT`} />
            <Fact label="Leverage" value={plan.leverage == null ? '—' : `${number(plan.leverage, 2)}×`} />
            <Fact label="Quantity per cell" value={number(plan.quantity_per_cell)} />
            {!isNeutral && <Fact label="Initial entry" value={number(plan.initial_market_quantity)} />}
            {Number(plan.initial_tp_reserve_quantity) > 0 && <Fact label="Initial entry quantity reserved for the overall TP" value={number(plan.initial_tp_reserve_quantity)} />}
            <Fact label="Take Profit" value={number(plan.take_profit_price)} />
            <Fact label="Stop Loss" value={number(plan.stop_loss_price)} />
            <Fact label="Range Mode" value={plan.range_mode} />
            <Fact label="Requested Range" value={plan.requested_range_pct == null ? '—' : `${number(plan.requested_range_pct, 6)} %`} />
            <Fact label="TP buffer" value={plan.take_profit_buffer_pct == null ? '—' : `${number(plan.take_profit_buffer_pct, 6)} %`} />
            <Fact label="SL from entry" value={plan.stop_loss_pct == null ? '—' : `${number(plan.stop_loss_pct, 6)} %`} />
            <Fact label="Planned loss at SL" value={plan.planned_stop_loss_risk_usdt == null ? '—' : `${number(plan.planned_stop_loss_risk_usdt)} USDT`} />
            <Fact label="Min. cell profit" value={plan.min_net_profit_usdt == null ? '—' : `${number(plan.min_net_profit_usdt)} USDT`} />
            <Fact label="Maker fee rate" value={percent(plan.maker_fee_rate)} />
            <Fact label="Taker fee rate" value={percent(plan.taker_fee_rate)} />
            <Fact label="Tick size" value={number(plan.tick_size)} />
            {!signedGrid && <><Fact label="Cycle/original limit" value={report.plan_available ? configuredCycleProgress({ ...plan, cycle_number: cycle.cycle_number }) : '—'} />
            <Fact label="Initial cycle limit" value={!report.plan_available ? '—' : plan.cycle_limit == null ? 'No limit' : number(plan.cycle_limit, 0)} /></>}
          </Box>
          <Typography variant="caption" color="text.secondary">Range in percentage = (upper − lower price) / lower price × 100. The saved plan at the end of the cycle is shown; earlier level changes were not separately archived.</Typography>
          <Typography fontWeight={800} sx={{ mt: 2, mb: 1 }}>Grid levels · {report.levels?.length || 0}</Typography>
          {report.levels?.length ? <Stack direction="row" useFlexGap flexWrap="wrap" gap={1}>{report.levels.map((level) => <Chip key={level.level_index} variant="outlined" size="small" label={`#${Number(level.level_index) + 1} · ${number(level.price)}`} />)}</Stack> : <Typography color="text.secondary">The levels of this cycle have not been preserved.</Typography>}
        </ReportSection>
        <ReportSection title="Order and fill log" subtitle={`${orders.length} orders · ${filled.length} filled · prices, quantities and statuses`}>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>All locally saved orders for this specific cycle are shown. Price and quantity come from the order record; for unfilled orders, the price is not a trade execution price. Fill times are not stored separately.</Typography>
          {orders.length ? <TableContainer sx={{ maxHeight: 450 }}><Table size="small" stickyHeader><TableHead><TableRow>
            <TableCell>Created</TableCell><TableCell>Modified</TableCell><TableCell>Purpose</TableCell><TableCell>Side</TableCell><TableCell>Status</TableCell><TableCell align="right">Level</TableCell><TableCell align="right">Price</TableCell><TableCell align="right">Quantity</TableCell><TableCell align="right">Accounting NET, USDT</TableCell>
          </TableRow></TableHead><TableBody>{orders.map((order) => <TableRow key={order.id}>
            <TableCell>{time(order.created_at)}</TableCell><TableCell>{time(order.updated_at)}</TableCell><TableCell>{ROLE[order.role] || order.role}{order.post_only ? ' · PostOnly' : ''}{order.reduce_only ? ' · reduceOnly' : ''}</TableCell><TableCell>{order.side} · {order.order_type}</TableCell><TableCell>{order.status}</TableCell><TableCell align="right">{order.level_index == null ? '—' : Number(order.level_index) + 1}</TableCell><TableCell align="right">{number(order.price)}</TableCell><TableCell align="right">{number(order.quantity)}</TableCell><TableCell align="right">{number(order.closed_pnl_usdt)}</TableCell>
          </TableRow>)}</TableBody></Table></TableContainer> : <Typography color="text.secondary">There are no order entries for the cycle.</Typography>}
        </ReportSection>
        {!signedGrid && <ReportSection title="Exchange closing fills" subtitle={`${report.exchange_trades?.length || 0} closing orders · prices, fees and NET`}>
          {report.exchange_trades?.length ? <TableContainer><Table size="small"><TableHead><TableRow>
            <TableCell>Closed</TableCell><TableCell>Side</TableCell><TableCell align="right">Quantity</TableCell><TableCell align="right">Entry</TableCell><TableCell align="right">Exit</TableCell><TableCell align="right">Gross PnL</TableCell><TableCell>Fee</TableCell><TableCell align="right">{isBinance ? "NET at market value" : "NET"}</TableCell>
          </TableRow></TableHead><TableBody>{report.exchange_trades.map((trade, index) => <TableRow key={`${trade.orderId}-${index}`}>
            <TableCell>{time(trade.closedAt)}</TableCell><TableCell>{trade.side}</TableCell><TableCell align="right">{number(trade.quantity)}</TableCell><TableCell align="right">{number(trade.entryPrice)}</TableCell><TableCell align="right">{number(trade.exitPrice)}</TableCell><TableCell align="right">{signedCycleMoney(trade.grossPnlUsdt)}</TableCell><TableCell>{cycleFeeTotalsText(trade.feeByAsset, number)}</TableCell><TableCell align="right">{signedCycleMoney(isBinance ? trade.netPnlMarketUsdt : trade.closedPnl)}</TableCell>
          </TableRow>)}</TableBody></Table></TableContainer> : <Typography color="text.secondary">Confirmed exchange closing history is not yet available.</Typography>}
        </ReportSection>}

      </Stack> : null}
    </DialogContent>
    <DialogActions>{onRefresh ? <Button onClick={onRefresh} disabled={loading}>Update report</Button> : null}<Button onClick={onClose}>Close</Button></DialogActions>
  </Dialog>;
}
