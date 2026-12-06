import { directedBudgetFacts } from '../budgetDisplay';
import { positionPriceFacts } from '../../positions/positionPriceFacts';
import { useEffect, useState } from 'react';
import { Box, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Tooltip, Typography } from '@mui/material';
import { useAccount } from '../../../app/AccountContext';
import GridFactColumns from './GridFactColumns';
import { GridCoinSettingsButton, GridFactSettingsButton, GridPositionStatus, GridProtectionLink } from './GridCoinSettings';
import GridOrderColumns, { GridOrderRow, GridPartialPartMarker, GridPartialRuleNote, GridOpeningFreezeNote } from './GridOrderColumns';
import { formatPositionPrice, formatPositionPriceChange, positionLiquidationDistancePct, formatLiquidationDistance, formatOpenOrderDistance, isLiquidationWarning } from '../../dashboard/dashboardDisplay';
import { neutralGridCenter, neutralOrderRemaining, neutralOrderWaitingReason, neutralOrderWaitingDetail, shortSellIsPendingPrice, shortClosingIsPendingPrice, neutralNativeTp } from '../neutralGridDisplay';
import { gridMarkRows, gridEconomicsMessages } from '../gridEconomics';

const number = (value, digits = 8) => value == null || String(value).trim() === '' || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString('en-US', { maximumFractionDigits: digits });
const money = value => value == null || String(value).trim() === '' || !Number.isFinite(Number(value)) ? '—' : `${Number(value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USDT`;
const color = value => value == null || !Number.isFinite(Number(value)) || Number(value) === 0 ? 'text.primary' : Number(value) > 0 ? 'success.main' : 'error.main';
const orderLabels = { OPEN: 'On the exchange', WAITING: 'Awaiting placement', SENT: 'Confirming', UNCERTAIN: 'Reconciliation needed' };

function orderUpdateTime(order) {
  const value = Number(order.proof?.updatedTime);
  return Number.isFinite(value) && value > 0 ? value : null;
}

function ExecutionHistory({ orders, coin }) {
  return <>
    <Typography variant="subtitle2" gutterBottom>Filled orders · {orders.length}</Typography>
    <Typography variant="body2" color="text.secondary">
      One line per order. The volume and average price take into account all of its confirmed executions, including partial ones. The time shows the last update of the order on the exchange.
    </Typography>
    {orders.length ? <TableContainer sx={{ mt: 1 }}>
      <Table size="small" aria-label="Grid order fills">
        <TableHead><TableRow>
          <TableCell>Update on the exchange</TableCell>
          <TableCell>Side</TableCell>
          <TableCell>Status</TableCell>
          <TableCell align="right">Filled, {coin}</TableCell>
          <TableCell align="right">Average price, USDT</TableCell>
          <TableCell align="right">Order</TableCell>
        </TableRow></TableHead>
        <TableBody>{orders.map(order => {
          const time = orderUpdateTime(order);
          const status = order.status === 'FILLED' ? 'Fully' : order.status === 'CANCELLED' ? 'Partially filled · remainder canceled' : 'Partially';
          return <TableRow key={order.id}>
            <TableCell>{time ? new Date(time).toLocaleString('en-US') : '—'}</TableCell>
            <TableCell>{order.side.toUpperCase()}</TableCell>
            <TableCell>{status}</TableCell>
            <TableCell align="right">{number(order.executed_quantity)}</TableCell>
            <TableCell align="right">{Number(order.avg_price) > 0 ? formatPositionPrice(order.avg_price) : '—'}</TableCell>
            <TableCell align="right">{order.exchange_order_id}</TableCell>
          </TableRow>;
        })}</TableBody>
      </Table>
    </TableContainer> : <Typography variant="body2" sx={{ mt: 1 }}>There are no confirmed fills yet.</Typography>}
  </>;
}

export default function NeutralGridFacts({ run, allOrders, exchange, positionState, onOpenSettings }) {
  const { api, accountId } = useAccount();
  const [economics, setEconomics] = useState(null);
  useEffect(() => {
    let stopped = false;
    let pending = false;
    let timer;
    setEconomics(null);
    async function refresh() {
      if (stopped || pending || document.hidden) return;
      window.clearTimeout(timer);
      pending = true;
      try {
        const result = await api.getNeutralEconomics(run.id);
        if (!stopped && result.runId === run.id) setEconomics({ ...result, accountId });
      } catch {
        if (!stopped) setEconomics({ accountId, runId: run.id, message: 'Failed to load exchange history.' });
      } finally {
        pending = false;
        if (!stopped && !document.hidden) timer = window.setTimeout(refresh, 30000);
      }
    }
    document.addEventListener('visibilitychange', refresh);
    refresh();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [api, accountId, run.id]);
  const accounting = economics?.accountId === accountId && economics?.runId === run.id ? economics : null;
  const pendingValue = accounting ? 'Unconfirmed' : 'Reconciling…';
  const net = value => value == null ? pendingValue : `${Number(value) > 0 ? '+' : ''}${money(value)}`;

  const orders = allOrders.filter(order => Object.hasOwn(orderLabels, order.status));
  const executed = allOrders
    .filter(order => order.exchange_order_id && Number(order.executed_quantity) > 0)
    .sort((left, right) => (orderUpdateTime(right) ?? 0) - (orderUpdateTime(left) ?? 0));
  const plan = run.plan, state = run.snapshot || {}, position = state.position || {};
  const short = plan.gridType === 'SHORT';
  const center = neutralGridCenter(plan), mark = state.markPrice;
  const coin = run.symbol.replace(/USDT$/, '');
  const nativeTp = neutralNativeTp(run, allOrders);
  const hasPosition = positionState === 'OPEN';
  const direction = { Buy: 'LONG', Sell: 'SHORT' }[position.side];
  const positionVolume = hasPosition ? `${number(position.size)} ${coin} · ${direction || 'Side not confirmed'}`
    : positionState === 'FLAT' ? 'No position' : 'Checking the position';
  const delta = center != null && Number(mark) > 0 ? Number(mark) - Number(center) : null;
  const liquidation = positionLiquidationDistancePct({ side: position.side, markPrice: mark, liquidationPrice: position.liqPrice });
  const fees = `maker ${number(Number(plan.makerFeeRate) * 100)}% · taker ${number(Number(plan.takerFeeRate) * 100)}%`;
  const transfer = run.auto_margin_transfer;
  const autoMarginPending = ['SUBMITTING', 'UNCERTAIN', 'ACCEPTED'].includes(transfer?.status);
  const autoMargin = autoMarginPending ? (transfer.status === 'ACCEPTED' ? 'We are waiting for confirmation' : 'Requires reconciliation')
    : !run.auto_margin_enabled ? 'Off'
      : ['BLOCKED', 'NO_FUNDS', 'UNCERTAIN'].includes(run.auto_margin_state?.status) || run.error_text ? 'Needs attention'
        : run.auto_margin_state?.message ? '<3% → double the buffer' : 'Awaiting review';
  const exitProtection = run.protection_trigger || state.exitProtection;
  const protectionValue = (pct, price, automaticPrice) => {
    if (pct == null && automaticPrice == null) return 'Off';
    if (exitProtection?.revision === run.protection_revision && price != null) {
      return `${formatPositionPrice(price)} USDT · ${exitProtection.side}`;
    }
    return `${pct == null ? `${formatPositionPrice(automaticPrice)} USDT automatically` : `${number(pct)}%`} · ${positionState === 'FLAT' ? 'waiting for the position' : 'reconciling'}`;
  };
  const groups = [
    ['GRID prices', positionPriceFacts({mark, average:hasPosition ? position.avgPrice : null,
      neutral:!short, center, side:hasPosition ? position.side : null}),
      'Mark Price is the current market valuation of the exchange. The average price of a position is the average price of the remaining open volume according to the exchange data. The sign shows how Mark differs from the average price of the position: (Mark − average price) / average price × 100%. This is price movement, without leverage and fees. Green - movement in favor of an open position, red - against it; for SHORT the colors are the opposite of LONG.' + (!short ? '\n\nThe center of the neutral grid is the saved central BUY/SELL level. The individual deviation compares the Mark to this center rather than to the average price of the position.' : '')],
    ['Result', [
      [exchange === 'BINANCE' ? 'Exchange closing fills · NET at current market valuation' : 'Exchange closing fills · NET', net(accounting?.closedNetUsdt), color(accounting?.closedNetUsdt)],
      ...gridMarkRows({ total: accounting?.totalNetUsdt, asOf: accounting?.asOfMs, mark: accounting?.markPrice }, net, color, pendingValue),
      ['Unrealized position PnL', money(position.unrealisedPnl), color(position.unrealisedPnl)],
      ['Open position quantity', positionVolume],
    ], exchange === 'BINANCE'
      ? 'Closing NET includes realized PnL and fees for the closed quantity. The cycle total at Mark includes all fills, the remaining position, actual fees and funding during the grid’s operation.'
      : 'Closing NET uses Bybit closing fills, including fees and funding allocated by the exchange. The cycle total at Mark uses all fills and counts actual funding once.'],
    ['Grid parameters', [
      ['Range', `${formatPositionPrice(plan.prices[0])} — ${formatPositionPrice(plan.prices.at(-1))} USDT`],
      ['Step', `${number(plan.stepPct, 4)}%`],
      ['Cell quantity', `${number(plan.quantity)} ${coin}`],
      ['Exchange TP · remaining quantity', nativeTp ? `${formatPositionPrice(nativeTp.price)} USDT · ${number(nativeTp.quantity)} ${coin}` : 'Unconfirmed'],
      ['Cycle', 'One run'],
      [plan.neutralInventoryPolicy === 'NEUTRAL_NET_PAIRS_V1' ? 'Full cell volumes closed' : 'Completed pairs', number(state.pairs)],
    ]],
    ['Margin', [
      ['Distance to liquidation', hasPosition ? formatLiquidationDistance(liquidation).replace(/^Distance to liquidation:? /, '') : '—', isLiquidationWarning({ side: position.side, markPrice: mark, liquidationPrice: position.liqPrice }) ? 'error.main' : 'text.primary'],
      ['Grid budget', money(plan.budget)],
      ...((plan.budgetSplit || {}).policy==='RESERVE_THEN_EQUAL_SIDES_V1' ? directedBudgetFacts(plan,'SHORT') : []),
      [exchange === 'BINANCE' ? 'Current isolated wallet' : 'Position margin now', money(exchange === 'BINANCE' ? run.marginFacts?.isolatedWallet ?? position.isolatedWallet : position.positionIM)],
      [exchange === 'BINANCE' ? 'Minimum for position' : 'Current position requirement', exchange === 'BINANCE' ? money(run.marginFacts?.positionInitialMargin) : 'No API data'],
      ...(exchange === 'BINANCE' ? [
        ['For open orders', money(run.marginFacts?.openOrderInitialMargin)],
        ['Total in progress', money(run.marginFacts?.inWorkUsdt)],
      ] : []),
    ], `Liquidation price: ${hasPosition && Number(position.liqPrice) > 0 ? `${formatPositionPrice(position.liqPrice)} USDT` : '—'}. Grid/exchange leverage: ${number(plan.leverage)}× / ${position.leverage == null ? '—' : `${number(position.leverage)}×`}. The budget determines the grid size. The full budgets of other grids are additionally reserved on top of the free funds of the exchange. ${exchange === 'BINANCE' ? `Total in work = isolated wallet + margin of open orders. The position minimum shows Binance's current Mark requirement. The breakdown is taken from a single Binance snapshot. Margin reconciliation: ${run.marginFacts?.asOfMs ? new Date(run.marginFacts.asOfMs).toLocaleString('en-US') : 'not confirmed'}.` : 'The current position margin is taken from the positionIM field of the Bybit snapshot.'} fee rate: ${fees}. ${plan.feeSource === 'NATIVE' ? 'Source - exchange API.' : 'Estimated rates - Demo assumption, API fee rate not confirmed.'}`],
    ['Protection', [
      ['Take Profit', <Stack direction="row" spacing={.5} alignItems="center"><Box component="span">{run.retained_tp_mode && run.retained_tp_mode !== 'SOFTWARE' ? (run.retained_tp_mode === 'NATIVE' ? `${formatPositionPrice(state.nativeTakeProfit?.price)} USDT` : run.retained_tp_mode === 'PENDING' ? 'Reconciling exchange TP' : 'Exchange TP requires attention') : run.cycle_native_tp_enabled ? (state.nativeTakeProfit?.status === 'OPEN' ? `${formatPositionPrice(state.nativeTakeProfit.price)} USDT` : run.cycle_tp_state?.status === 'NO_RESIDUAL' ? 'No unallocated quantity available for TP' : ['OFF','FLAT'].includes(run.cycle_tp_state?.status) ? 'Off / no position' : run.cycle_tp_state?.status === 'BLOCKED' ? `TP requires attention: ${run.cycle_tp_state.message || 'check the exchange'}` : 'Reconciling exchange TP for the remaining quantity') : protectionValue(run.take_profit_pct, exitProtection?.takeProfitPrice, run.plan.automaticTakeProfitPrice)}</Box>
        <GridCoinSettingsButton edit section="PROTECTION" symbol={run.symbol} onClick={() => onOpenSettings('PROTECTION')} />
      </Stack>],
      ['Stop Loss', protectionValue(run.stop_loss_pct, exitProtection?.stopLossPrice)],
      ['Auto margin', <GridProtectionLink symbol={run.symbol} value={autoMargin} hint={run.auto_margin_state?.message}
        color={run.auto_margin_enabled ? 'text.primary' : 'error.main'} onClick={() => onOpenSettings('PROTECTION')} />],
      ['BUY grid exit protection', 'Not supported'],
    ]],
  ];
  return <>
    <GridFactColumns symbol={run.symbol} groups={groups} renderInfo={title => title === 'Result' ? <>
      <Stack spacing={.5} sx={{ mb: 2 }}>
        <Typography variant="body2">Actual fees: {accounting?.feesUsdt == null ? pendingValue : money(accounting.feesUsdt)}</Typography>
        <Typography variant="body2">Funding during operation: {net(accounting?.fundingUsdt)}</Typography>
        {accounting?.feeMarks?.BNB ? <Typography variant="caption" color="text.secondary">
          BNB fees are based on the current Mark BNB/USDT {formatPositionPrice(accounting.feeMarks.BNB.price)}.
        </Typography> : null}
        {gridEconomicsMessages(accounting).map(message =>
          <Typography key={message} variant="body2" color="text.secondary">{message}</Typography>)}
      </Stack>
      <ExecutionHistory orders={executed} coin={coin} />
    </> : null} renderExtraActions={group => <GridFactSettingsButton group={group} symbol={run.symbol} onOpen={onOpenSettings} />} />
    {run.status === 'POSITION_ONLY' ? <GridPositionStatus /> : null}
    <GridOpeningFreezeNote state={run.opening_freeze} />
    <GridOrderColumns orders={orders} confirmedOrderIds={state.ordersReconciled ? state.nativeOpenOrderIds : []} separateWaiting={run.cycle_risk_budget_enabled} sideLabels={short ? { Buy: 'BUY · close SHORT', Sell: 'SELL · increase SHORT' } : { Buy: 'BUY · purchase', Sell: 'SELL · sale' }}
      renderOrder={(order, _side, sideColor) => <GridOrderRow key={order.id}
        positionDistance={hasPosition && !shortClosingIsPendingPrice(order,run) && !shortSellIsPendingPrice(order,run) ? formatOpenOrderDistance(order.price, position.avgPrice) : null}
        price={<Typography color={sideColor} fontWeight={800}>{shortClosingIsPendingPrice(order,run) ? 'Price is being prepared' : shortSellIsPendingPrice(order,run) ? 'Price set on placement' : order.price == null ? 'Market' : formatPositionPrice(order.price)}</Typography>}
        distance={shortClosingIsPendingPrice(order,run) ? 'Closing SHORT' : shortSellIsPendingPrice(order,run) ? 'Above market' : short && order.side === 'Buy' && Number(order.price) >= Number(mark) ? 'Checking the execution' : short && order.side==='Sell' && Number(order.price)<=Number(mark) ? 'Checking the execution' : formatOpenOrderDistance(order.price, mark)}
        quantity={<Tooltip title={`Order remainder, ${coin}. Ordered: ${number(order.quantity)}; filled: ${number(order.executed_quantity)}.`}>
          <Typography textAlign="right">{number(neutralOrderRemaining(order))} {coin}</Typography>
        </Tooltip>}>
        <Typography variant="caption" color="text.secondary">{order.kind === 'TP' ? 'Take Profit · ' : order.kind === 'ENTRY' ? 'entry · ' : order.proof?._neutralInventory?.role === 'CLOSING' ? 'Close only · ' : order.proof?._neutralInventory?.role === 'OPENING' ? 'Position entry · ' : ''}{order.status === 'WAITING' ? neutralOrderWaitingReason(order,run) : order.status === 'OPEN' && (!state.ordersReconciled || !Array.isArray(state.nativeOpenOrderIds) || !state.nativeOpenOrderIds.includes(String(order.exchange_order_id))) ? 'Checking on the exchange' : orderLabels[order.status]}</Typography>
        <GridPartialPartMarker order={order} cellQuantity={plan.quantity} coin={coin} />
        {neutralOrderWaitingDetail(order,run) ? <Box component="details" sx={{ fontSize: '0.75rem', color: 'text.secondary' }}>
          <Box component="summary" sx={{ cursor: 'pointer' }}>Waiting details</Box>
          <Typography variant="caption">{neutralOrderWaitingDetail(order,run)}</Typography>
        </Box> : null}
      </GridOrderRow>} />
    <GridPartialRuleNote active={plan.partialFillPolicy === 'PARTIAL_SLICE_CLOSE_V1'} />
    <Typography variant="caption" display="block" color="text.secondary" sx={{ mt: 1 }}>{short ? 'Falling prices favor SHORT. BUY realizes PnL and reduces the position; SELL increases it again.' : plan.neutralInventoryPolicy === 'NEUTRAL_NET_PAIRS_V1' ? 'Partial quantity gets its own ReduceOnly close. While a position is open, opposing entries are removed; the symmetric grid returns when flat. Minimum profit for a partial cell is proportional to its quantity.' : 'One-way: BUY decreases SHORT or increases LONG; SELL decreases LONG or increases SHORT.'} After complete execution, the normal cell changes sides. Take Profit closes the balance without a new entry; shows the volume of the current TP order.</Typography>
    <Typography variant="caption" display="block" color="text.secondary" sx={{ mt: 1.5 }}>Latest exchange reconciliation: {state.observedAt ? new Date(state.observedAt).toLocaleString('en-US') : 'We are waiting for data'}{plan.feeSource === 'EXPLICIT_DEMO_ASSUMPTION' ? ` · fee rate for calculation: ${fees} — Demo assumption` : ''}</Typography>
  </>;
}
