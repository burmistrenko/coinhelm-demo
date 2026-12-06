import GridEntryQuote from '../features/grid/components/GridEntryQuote';
import { longReplenishmentHelp } from '../features/grid/gridReplenishment';
import { PlannedGridRange } from '../features/grid/components/GridRangeDisplay';
import { gridAutomationSetupDisabledReason, normalizeGridAutomationDraft } from '../features/grid/gridAutomationAvailability';
import FormControlLabel from '../components/ControlLabel';
import { positionPriceFacts } from '../features/positions/positionPriceFacts';
import { notifyCoinStarted } from '../features/liquidation/liquidationReminder';
import { directedBudgetFacts } from '../features/grid/budgetDisplay';
import PartialPositionClose from '../features/positions/components/PartialPositionClose';
import GridCancellationHistory from '../features/grid/components/GridCancellationHistory';
import { EventNotice } from '../components/FloatingNotice';
import CompletedProcessReport from '../features/reports/components/CompletedProcessReport';
import GridFactColumns from '../features/grid/components/GridFactColumns';
import GridOrderColumns, { GridOrderRow, GridPartialPartMarker, GridPartialRuleNote, GridOpeningFreezeNote, GridFrozenOrderMarker } from '../features/grid/components/GridOrderColumns';
import { frozenLongOrders } from '../features/grid/gridOrderDisplay';
import GridAutoMarginHealth from '../features/grid/components/GridAutoMarginHealth';
import {
  GridAutoMarginSetting, GridCoinDialog, GridCoinSettingsButton, GridFactSettingsButton, gridLifecycleActions, GridManagementMenu,
  GridMarginAmount, GridMarginSettings, GridPositionStatus, GridProtectionLink, GridProtectionSections, GridSettingsFacts,
} from '../features/grid/components/GridCoinSettings';
import { autoMarginStatus } from '../features/grid/gridAutoMarginStatus.js';
import { GRID_BUY_STREAK_FACT_MISSING, gridAutoMarginBlockedReason, gridAutomationBlockedReason, gridBuyStreakBlockedReason, gridDownsideBlockedReason, latestGridSymbolRow } from '../features/grid/gridAutoMarginPolicy.js';
import { useGridBuyStreakRequests } from '../features/grid/hooks/useGridBuyStreakRequests.js';
import { useGridAutomationRequests } from '../features/grid/hooks/useGridAutomationRequests.js';
import { useGridAutoMarginRequests } from '../features/grid/hooks/useGridAutoMarginRequests.js';
import GridAutoMarginRecovery from '../features/grid/components/GridAutoMarginRecovery';
import { useGridDownsideRequests } from '../features/grid/hooks/useGridDownsideRequests.js';
import { DOWNSIDE_BUFFER_INVALID, downsideBufferChanged, downsideBufferText } from '../features/grid/gridDownsideRequest.js';
import GridSettingRecovery from '../features/grid/components/GridSettingRecovery';
import NeutralGridPanel from '../features/grid/components/NeutralGridPanel';
import GridSymbolActionDialog from '../features/grid/components/GridSymbolActionDialog';
import { GridCreationFields, GridCreationForm, GridCreationNumber, GridCreationProtectionFields } from '../features/grid/components/GridCreationForm';
import { GridPositionBuildFacts } from '../features/grid/components/GridPositionBuild';
import AddOutlinedIcon from '@mui/icons-material/AddOutlined';
import GridSessionCard from '../features/grid/components/GridSessionCard';
import GridBuyStreakControl from '../features/grid/components/GridBuyStreakControl';
import GridAutomationControls, { GridAutomationSwitches } from '../features/grid/components/GridAutomationControls';
import { confirmGridAutomationForWorkspace } from '../features/grid/gridAutomationConfirmedState.js';
import GridOrderPriceControl from '../features/grid/components/GridOrderPriceControl';
import GridMarginReturn from '../features/grid/components/GridMarginReturn';
import GridExtraBuyControl from '../features/grid/components/GridExtraBuyControl';
import { LifebuoyOrderMarker, useLifebuoyHistory } from '../features/grid/components/LifebuoyReports';
import { scopedPairs, pairTotals } from '../features/grid/lifebuoyReports';
import GridLifebuoyControl from '../features/grid/components/GridLifebuoyControl';
import GridRestoreControl from '../features/grid/components/GridRestoreControl';
import { readGridWorkspace, saveGridWorkspace, retainWorkingEconomics, workingEconomicsRefreshing } from '../features/grid/gridWorkspaceState';
import { downsideProtectionStatus } from '../features/grid/gridDownsideProtection.js';
import { retainConfirmedGridMargin } from '../features/grid/gridMarginSnapshot.js';
import { gridSellStrategies, gridSellStrategyLabel } from '../features/grid/gridSellStrategy';
import { describeGridStrategy } from '../features/grid/gridStrategyDescription.js';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert, Box, Button, Card, CardContent, Chip, CircularProgress, ClickAwayListener,
  Dialog, DialogActions, DialogContent, DialogTitle, Divider, MenuItem, Skeleton, Stack, Switch, Table, TableBody, TableCell, TableContainer,
  TableHead, TableRow, TextField, Tooltip, IconButton, Typography,
} from '@mui/material';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import PlayArrowOutlinedIcon from '@mui/icons-material/PlayArrowOutlined';
import ReplayOutlinedIcon from '@mui/icons-material/ReplayOutlined';
import SupportOutlinedIcon from '@mui/icons-material/SupportOutlined';
import ShowChartOutlinedIcon from '@mui/icons-material/ShowChartOutlined';
import StopOutlinedIcon from '@mui/icons-material/StopOutlined';
import PauseCircleOutlineOutlinedIcon from '@mui/icons-material/PauseCircleOutlineOutlined';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import { useNavigate } from 'react-router-dom';
import { useAccount } from '../app/AccountContext';
import ConfirmationDialog from '../components/ConfirmationDialog';
import { useGridOperations } from '../features/grid/components/GridOperationsProvider';
import { gridOwnPartialCloseRecoveryAllowed } from '../features/grid/gridOperations';
import FloatingNotice from '../components/FloatingNotice';
import ModuleAccountGate from '../components/ModuleAccountGate';
import GridMarketStudyPanel from '../features/grid/components/GridMarketStudyPanel';
import GridCycleReport from '../features/grid/components/GridCycleReport';
import { applyMarketStudyToDraft } from '../features/grid/gridMarketStudy';
import { formatPositionPrice, positionPriceChangePct, formatOpenOrderDistance, formatLiquidationDistance, positionLiquidationDistancePct, isLiquidationWarning } from '../features/dashboard/dashboardDisplay';
import { allCyclesMarkedToStop, canChangeCyclePolicy, cyclePolicyRows, workingCycleProgress } from '../features/grid/gridCyclePolicy';
import { readCycleRequest, saveCycleRequest, clearCycleRequest } from '../features/grid/gridCycleRequest';
import { captureCycleContext } from '../features/grid/gridCycleContext';
import { gridCycleConfirmationReason } from '../features/grid/gridCycleConfirmation';
import { readStopRequest, saveStopRequest, clearStopRequest } from '../features/grid/gridStopRequest';
import { readSymbolActionRequest, saveSymbolActionRequest, clearSymbolActionRequest, symbolActionRecoveryNotice, readRestartRequest, restartRequestValid } from '../features/grid/gridSymbolActionRequest';
import { captureStopContext, gridStopConfirmationReason } from '../features/grid/gridStopConfirmation';
import { gridParameterFacts } from '../features/grid/gridParameterFacts';
import { buyPauseLabel, buyPauseConfirmation } from '../features/grid/gridBuyPause';
import { gridBuyConfirmationReason } from '../features/grid/gridBuyConfirmation';
import { gridKeepConfirmationReason } from '../features/grid/gridKeepConfirmation';
import {
  gridKeepProtectionDisclosure, gridKeepProtectionEditReason, gridKeepProtectionHandoff, gridKeepProtectionReturn,
  gridProtectionRequestApplied, gridProtectionRequestMode, gridProtectionRequestStart, gridProtectionRequestUnmount,
  KEEP_PROTECTION_EDITOR_BUSY, KEEP_PROTECTION_TARGET_GONE,
} from '../features/grid/gridKeepProtection';
import { readBuyRequests, saveBuyRequest, clearBuyRequest, buyRequestNotice } from '../features/grid/gridBuyRequest';
import {
  clearProtectionRequest, prepareProtectionRequest, protectionLookupFailure, protectionLookupStep,
  protectionRequestIdentity, protectionRequestMatchesContext, protectionSeedAfterProof, readProtectionRequest, readProtectionStored,
  saveProtectionRequest, PROTECTION_RECOVERY_TEXT, PROTECTION_REQUEST_BUSY, PROTECTION_REQUEST_CONTEXT_BLOCKED,
  PROTECTION_REQUEST_REFUSED, PROTECTION_REQUEST_SEALED, PROTECTION_REQUEST_STORAGE_BLOCKED, PROTECTION_SEAL_LABEL,
} from '../features/grid/gridProtectionRequest';
import {
  clearMarginRequest, marginLookupFailure, marginLookupStep, marginRecoveryView, marginRequestIdentity,
  marginRequestMatchesContext, marginRequestPayload, prepareMarginRequest, readMarginRequest, readMarginStored,
  saveMarginRequest, MARGIN_REQUEST_BUSY, MARGIN_REQUEST_CONTEXT_BLOCKED, MARGIN_REQUEST_NOT_SENT,
  MARGIN_REQUEST_REFUSED, MARGIN_REQUEST_REJECTED, MARGIN_REQUEST_SEALED, MARGIN_REQUEST_STORAGE_BLOCKED,
  MARGIN_REQUEST_LOOKUP_FAILED, MARGIN_REQUEST_UNREADABLE,
} from '../features/grid/gridMarginRequest';
import { gridOrdersWithPairs } from '../features/grid/gridOrderDisplay';
import {
  gridConfirmationSessions, gridDecimalInput, gridFirstEntryPrice, gridFirstEntryPriceMovePct, gridMarginAmountError, gridMarginGuardStep,
  gridPositionState, gridProtectionChangeSet, gridProtectionGuardStep, gridProtectionQuoteAdmitted, gridStopPositionReason,
  GRID_PROTECTION_SETTINGS_READ_ONLY, gridProtectionSettingsReadOnly,
  positionMarginSnapshot, positionProtectionSnapshot,
} from '../features/grid/gridPositionControl';
import { withGridStopLoss } from '../features/grid/gridProfitProtection';
import { explicitGridDraft, initialGridLots } from '../features/grid/gridSetupGeometry';
import { gridRequestConfig } from '../features/grid/gridRequestConfig';
import { isTerminalGridStatus, gridPositionForSymbol, visibleWorkingGridSymbols, gridSymbolCommandResult, gridRestartRecoveryResult, gridAdditionResult } from '../features/grid/gridStatus';
import { coinName, marketOptions, normalizeSymbol } from '../features/market/marketComparison';
import GridCoinTitle, { GridStrategyBadge } from '../features/grid/components/GridCoinTitle';
import { currentGridAccounting, gridEconomicsKey, gridEconomicsValues, gridMarkRows, gridEconomicsMessages } from '../features/grid/gridEconomics';

const MAX_COINS = 12;
const money = (value, digits = 2) => (typeof value === 'number' || typeof value === 'string') && String(value).trim() !== '' && Number.isFinite(Number(value)) ? Number(value).toLocaleString('en-US', { maximumFractionDigits: digits }) : '—';
const money2 = (value) => (typeof value === 'number' || typeof value === 'string') && String(value).trim() !== '' && Number.isFinite(Number(value)) ? Number(value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '—';
const signedMoney2 = (value) => value != null && String(value).trim() !== '' && Number.isFinite(Number(value))
  ? `${Number(value) > 0 ? '+' : Number(value) < 0 ? '−' : ''}${money2(Math.abs(Number(value)))} USDT`
  : '—';
const signedMoneyPrecise = (value) => value != null && String(value).trim() !== '' && Number.isFinite(Number(value))
  ? `${Number(value) > 0 ? '+' : Number(value) < 0 ? '−' : ''}${Math.abs(Number(value)).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 8 })} USDT`
  : '—';
function GridWorkspaceSkeleton() {
  return <Stack spacing={2.5} sx={{ minWidth: 0 }}>
    <Card><CardContent><Stack direction={{ xs: 'column', md: 'row' }} spacing={2} alignItems={{ md: 'center' }}><Box flexGrow={1}><Skeleton width="35%" height={34} /><Skeleton width="75%" /></Box><Skeleton variant="rounded" width={150} height={36} /><Skeleton variant="rounded" width={110} height={32} /></Stack></CardContent></Card>
    <Card variant="outlined"><CardContent><Skeleton width="30%" height={30} /><Skeleton variant="rounded" height={220} sx={{ mt: 2 }} /></CardContent></Card>
    <Card variant="outlined"><CardContent><Skeleton width="25%" height={30} /><Skeleton variant="rounded" height={180} sx={{ mt: 2 }} /></CardContent></Card>
  </Stack>;
}

// the two «free» numbers (exchange balance vs. what this launch can use) are
// shown together, from the calculation's own fields; nothing is computed here.
function QuoteFunds({ quote }) {
  if (quote?.nativeAvailableUsdt == null || quote?.availableUsdt == null) return null;
  return <Card variant="outlined"><CardContent>
    <Table size="small"><TableBody>
      <TableRow><TableCell>Free on the exchange, USDT</TableCell><TableCell align="right">{money2(quote.nativeAvailableUsdt)}</TableCell></TableRow>
      <TableRow><TableCell>Reserved for other grids and the Calculator, USDT</TableCell><TableCell align="right">{money2(quote.neutralReservedUsdt)}</TableCell></TableRow>
      <TableRow><TableCell><b>Available for this launch, USDT</b></TableCell><TableCell align="right"><b>{money2(quote.availableUsdt)}</b></TableCell></TableRow>
      {quote.requiredMarginUsdt != null ? <TableRow><TableCell>Required to launch, USDT</TableCell><TableCell align="right">{money2(quote.requiredMarginUsdt)}</TableCell></TableRow> : null}
    </TableBody></Table>
  </CardContent></Card>;
}

function PlanCard({ plan }) {
  return <Card variant="outlined"><CardContent>
    <Stack direction="row" spacing={1} alignItems="center"><Typography variant="h6" fontWeight={900}>{plan.symbol}</Typography><Chip size="small" color={plan.normal ? 'success' : 'error'} label={plan.normal ? 'Fine' : 'Not normal'} /><Box flexGrow={1} /><Typography color="text.secondary">{money(plan.investmentUsdt, 2)} USDT · {plan.leverage}×</Typography></Stack>
    <Chip size="small" variant="outlined" sx={{ mt: 1 }} label={gridSellStrategyLabel(plan.sellStrategy)} />
    <GridPositionBuildFacts plan={plan} />
    {plan.entryPrice != null ? <Alert severity="info" sx={{ mt: 1 }}>Awaiting BUY at {plan.entryPrice} USDT · PostOnly · maker fee at the applicable rate. Grid cell orders appear after a full fill. Subsequent cycles use Market. On Binance, the running bot places TP after detecting the fill; the selected SL is placed in advance.</Alert> : null}
    {plan.blockers?.map((text) => <Alert severity="error" key={text} sx={{ mt: 1 }}>{text}</Alert>)}
    {plan.warnings?.map((text) => <Alert severity="warning" key={text} sx={{ mt: 1 }}>{text}</Alert>)}
    {plan.longEntryRisk ? <Alert severity={plan.longEntryRisk.passes ? 'info' : 'warning'} sx={{ mt: 1 }}>
      Fall to the lowest BUY without sales or margin top-ups. Estimated collateral at entry {money(plan.longEntryRisk.estimatedCollateralUsdt, 4)} USDT, estimated requirement {money(plan.longEntryRisk.requiredCollateralUsdt, 4)} USDT.
      {plan.longEntryRisk.passes ? " After entering, the worker will re-check the position's collateral." : null}
    </Alert> : null}
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4,1fr)' }, gap: 1.5, mt: 2 }}>
      {[...directedBudgetFacts(plan, 'LONG'), ['Center', money(plan.centerPrice, 8)], ['Boundaries by step', `${money(plan.lowerPrice, 8)} — ${money(plan.upperPrice, 8)}`], ['Range from entry / center, %', <PlannedGridRange plan={plan} />], ['BUY / SELL at the start', `${plan.buyCells ?? plan.gridCount / 2} / ${plan.initialSellCells ?? 1}${Number(plan.initialTpReserveQty) > 0 ? ' + 1 TP' : ''}`], ['Step', `${money(plan.stepPct)}%`], ...(plan.sellStrategy === 'SOURCE_PAIRS_V1' ? [['Pair closing rule', plan.initialClosePolicy === 'INITIAL_ENTRY_LADDER_V1' ? 'Initial lots form a ladder; subsequent pairs are one step from their own entry' : plan.pairClosePolicy === 'ACTUAL_SOURCE_STEP_V1' ? 'One step from actual entry, including initial lots' : 'Saved ladder · separate migration required'], ...(plan.initialPairClosePrice ? [[plan.initialClosePolicy === 'INITIAL_ENTRY_LADDER_V1' ? 'Nearest closing order in the initial ladder' : 'Initial lot closing price', `${money(plan.initialPairClosePrice, 8)} USDT${plan.initialClosePolicy === 'INITIAL_ENTRY_LADDER_V1' ? ' · then at the grid step' : ' · each regular lot'}`]] : [])] : []), ...(plan.tpReferencePolicy === 'LAST_CLOSING_ORDER_V1' ? [['TP reference · last SELL', money(plan.takeProfitReferencePrice, 8)], ['TP offset', `${money(plan.effectiveTakeProfitPct)}%${plan.takeProfitPct == null ? ' · automatically' : ''}`]] : []), ['TP / SL', `${money(plan.takeProfitPrice, 8)} / ${plan.stopLossPrice ? money(plan.stopLossPrice, 8) : 'off'}`], ['Cell order', `${money(plan.orderNotionalUsdt, 2)} USDT`], ['Lowest cell NET', `${money(plan.worstCell?.netUsdt)} USDT`], ['First entry', `${money(plan.initialMarketQty, 8)} ${coinName(plan.symbol)}${plan.positionBuildMode === 'GRADUAL' && Number(plan.initialMarketQty) === 0 ? '' : plan.entryMode === 'CELL_AND_TP' ? ` · ${plan.initialSellCells ?? 1} SELL + 1 TP` : plan.entryMode === 'SINGLE_CELL' ? ' · 1 cell' : ''}`], ['Maximum volume', plan.maximumPositionQty == null ? '—' : `${money(plan.maximumPositionQty, 8)} ${coinName(plan.symbol)}`], ['Risk at full SL', plan.plannedStopLossRiskUsdt == null ? '—' : `${money2(plan.plannedStopLossRiskUsdt)} USDT`]].map(([label, value]) => <Box key={label}><Typography variant="caption" color="text.secondary">{label}</Typography><Typography fontWeight={800}>{value}</Typography></Box>)}
    </Box>
    <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1.5 }}>Maker: {money(Number(plan.makerFeeRate) * 100, 3)}% · Taker: {money(Number(plan.takerFeeRate) * 100, 3)}% · source: {plan.makerFeeSource}. The minimum includes a taker entry and a maker exit; funding and slippage are excluded.</Typography>
  </CardContent></Card>;
}

// the pencil also needs the protection-specific readiness (Demo: confirmed OPEN owned position).
function TakeProfitEdit({ symbol, positionControls }) {
  return <GridCoinSettingsButton edit section="PROTECTION" symbol={symbol}
    onClick={() => positionControls.open('PROTECTION')}
    disabled={!positionControls || positionControls.disabled || Boolean(positionControls.protectionReason)}
    disabledReason={positionControls?.protectionReason || ''} />;
}

// the "Market move to order price" column measures from the confirmed
// position Mark price only (display). Order currentPrice stays the executable book for editors.
function OrderFlow({ openingFreeze = null, cellQuantity, partialRule = false, positionAverage, markPrice = null, fixedPairTargets = false, shiftEnabled = false, positionControls, orders = [], exchangeOrders = [], pairs = [], accountId, accountTitle, runId, symbol, cycleNumber, cycleGeneration, takeProfitPrice, exchangeSnapshotAvailable, onPriceChanged, loading = false, error = '' }) {
  if (loading) return <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' }, gap: 1.5, mt: 1.5 }}>
    {[0, 1].map((item) => <Card key={item} variant="outlined"><CardContent><Skeleton width="45%" /><Skeleton height={30} /><Skeleton height={30} /></CardContent></Card>)}
  </Box>;
  const active = exchangeSnapshotAvailable
    ? [...gridOrdersWithPairs({ orders, exchangeOrders, pairs, accountId, runId, symbol, cycleNumber, cycleGeneration, takeProfitPrice }),
      ...frozenLongOrders({ orders, state: openingFreeze, symbol, cycleNumber })]
    : [];
  // LONG shows its waiting orders with their reason, as SHORT/Neutral do.
  if (exchangeSnapshotAvailable) {
    const currentPrice = active.find(row => row.currentPrice != null)?.currentPrice;
    for (const order of orders) {
      if (order.status !== 'WAITING_POST_ONLY' || (cycleNumber != null && Number(order.cycle_number) !== Number(cycleNumber))) continue;
      active.push({ ...order, status: 'WAITING', currentPrice, waitingReason: order.proof?.waitingReason || null });
    }
  }
  return <>
    <GridOpeningFreezeNote state={openingFreeze} />
    {!exchangeSnapshotAvailable ? <Alert severity="warning" sx={{ mt: 1.5 }}>{error || 'It was not possible to obtain a fresh list of open exchange orders.'} Old local records are hidden until the next successful reconciliation.</Alert> : null}
    <GridOrderColumns orders={active} separateWaiting renderOrder={(row, side, color) => {
      if (row.status === 'WAITING') return <GridOrderRow key={row.id} paired={false}
        distance={formatOpenOrderDistance(row.price, markPrice)}
        quantity={<Typography textAlign="right">{money(row.quantity, 8)} {coinName(symbol)}</Typography>}
        price={<Typography color={color} fontWeight={800}>{money(row.price, 8)}</Typography>}>
        <Chip size="small" variant="outlined" sx={{ mt: .25 }} label="Waiting to be sent to the exchange" />
        {row.waitingReason ? <Box component="details" sx={{ fontSize: '0.75rem', color: 'text.secondary' }}>
          <summary>Why it waits</summary>
          <Typography variant="caption">{row.waitingReason}</Typography>
        </Box> : null}
      </GridOrderRow>;
      const conditionalTakeProfit = row.role === 'POSITION_TP';
      const finalTakeProfit = row.role === 'FINAL_CLOSE' || conditionalTakeProfit;
      return <GridOrderRow key={row.id} paired={Boolean(row.pair)} highlighted={finalTakeProfit}
        positionDistance={formatOpenOrderDistance(row.price, positionAverage)}
        distance={formatOpenOrderDistance(row.price, markPrice)}
        quantity={<Typography textAlign="right">{row.fullPosition ? 'Entire position' : <>{money(row.quantity, 8)} {coinName(symbol)}</>}</Typography>}
        price={<Stack direction="row" spacing={.5} alignItems="center" useFlexGap flexWrap="wrap">
          <Typography color={color} fontWeight={800}>{money(row.price, 8)}</Typography>
          {row.frozen ? null : finalTakeProfit ? <TakeProfitEdit symbol={symbol} positionControls={positionControls} /> :
            <GridOrderPriceControl fixedPairTarget={fixedPairTargets && side === 'Sell' && !row.pair} shiftEnabled={shiftEnabled} order={row} accountTitle={accountTitle} accountId={accountId}
              runId={runId} symbol={symbol} cycleGeneration={cycleGeneration} onDone={onPriceChanged}
              onAddMargin={(amountUsdt, onDone) => positionControls.open('MARGIN', { amountUsdt, onDone })}
              marginDisabled={positionControls?.disabled} />}
        </Stack>}>
        {row.manual_price ? <Typography variant="caption" color="text.secondary">Manual price</Typography> : null}
        {row.post_only ? <Chip size="small" variant="outlined" label="PostOnly" sx={{ mt: .25 }} /> : null}
        {row.manual_cancelled ? <Chip size="small" variant="outlined" color="warning" label="Cancelled manually" sx={{ mt: .25 }} /> : null}
        {row.trading_retired ? <Chip size="small" variant="outlined" color="warning" label="Withdrawn from trading" sx={{ mt: .25 }} /> : null}
        {row.closed_pnl_usdt != null && row.closed_pnl_usdt !== '' ? <Typography variant="caption" color="text.secondary">Closed with result {money(row.closed_pnl_usdt, 8)} USDT</Typography> : null}
        <GridPartialPartMarker order={row} cellQuantity={cellQuantity} coin={coinName(symbol)} />
        {row.frozen ? <GridFrozenOrderMarker state={openingFreeze} /> : null}
        {conditionalTakeProfit ? <Chip size="small" color="info" variant="outlined" label={`TP · ${row.orderType} · ${row.status === 'Triggered' ? 'triggered' : 'waiting for trigger'}`} /> : finalTakeProfit ? <Chip size="small" color="info" variant="outlined" label="Final TP" /> : null}
        {row.pair ? <LifebuoyOrderMarker pair={row.pair} side={side} /> : null}
      </GridOrderRow>;
    }} />
    <GridPartialRuleNote active={partialRule} />
  </>;
}

// LONG0014: a click on one of these is a deliberate move to another control; focus is never pulled back from it.
const GRID_TITLE_INTERACTIVE = 'a[href],button,input,select,textarea,label,summary,[tabindex],[contenteditable="true"],[role="button"],[role="combobox"],[role="link"],[role="menuitem"],[role="option"],[role="tab"],[role="switch"],[role="checkbox"],[role="radio"]';

function GridTitle({ workerOnline, symbols, neutralRuns = [] }) {
  const [open, setOpen] = useState(false);
  // LONG0014: when the tooltip was shown while the title owned focus, a passive outside click that drops focus to
  // <body> returns it to the title once. Hover/click without focus, Escape and toggle-close never move focus.
  const triggerRef = useRef(null);
  const restoreFocusRef = useRef(false);
  const restoringFocusRef = useRef(false);
  const restoreFocusEventRef = useRef(null);
  const triggerFocused = () => Boolean(triggerRef.current) && document.activeElement === triggerRef.current;
  const show = () => { restoreFocusRef.current = triggerFocused(); setOpen(true); };
  const dismiss = () => { restoreFocusRef.current = false; setOpen(false); };
  const handleOpen = (event) => {
    // The restoring .focus() must not reopen the tooltip (MUI may open later with that same focus event).
    const nativeEvent = event?.nativeEvent ?? event;
    if (nativeEvent && nativeEvent === restoreFocusEventRef.current) { restoreFocusEventRef.current = null; return; }
    show();
  };
  // mouseleave/blur closes keep restore eligibility (the pointer leaves before the outside click); Escape clears it.
  const handleClose = (event) => { if (event?.type === 'keydown') restoreFocusRef.current = false; setOpen(false); };
  const handleClickAway = (event) => {
    const restore = restoreFocusRef.current;
    restoreFocusRef.current = false;
    setOpen(false);
    const trigger = triggerRef.current;
    if (!restore || !trigger?.isConnected) return;
    const focused = document.activeElement;
    if (focused && focused !== document.body && focused !== document.documentElement) return;
    if (event?.target?.closest?.(GRID_TITLE_INTERACTIVE)) return;
    restoringFocusRef.current = true;
    try { trigger.focus({ preventScroll: true }); } finally { restoringFocusRef.current = false; }
  };
  const handleFocus = (event) => {
    if (restoringFocusRef.current) { restoreFocusEventRef.current = event.nativeEvent; return; }
    if (open) restoreFocusRef.current = true;
  };
  const handleBlur = (event) => { if (event.relatedTarget && event.relatedTarget !== triggerRef.current) restoreFocusRef.current = false; };
  const active = [...symbols.filter((row) => row.status === 'RUNNING').map((row) => row.symbol), ...neutralRuns.map(run => `${run.symbol} · ${run.plan?.gridType === 'SHORT' ? 'SHORT' : 'neutral'}`)];
  const status = `${workerOnline ? 'Grid worker is online' : 'Grid worker is offline'}. ${active.length ? `Active grids: ${active.join(', ')}` : 'No active grids'}.`;
  return <ClickAwayListener onClickAway={handleClickAway}>
    <Box sx={{ flexShrink: 0, display: 'flex', alignItems: 'center' }}>
      <Tooltip title={status} arrow open={open} onOpen={handleOpen} onClose={handleClose} disableTouchListener>
        <Box component="button" type="button" ref={triggerRef} aria-label={`Multi-grid. ${status}`} onFocus={handleFocus} onBlur={handleBlur} onClick={() => (open ? dismiss() : show())} onKeyDown={(event) => { if (event.key === 'Escape') dismiss(); }} sx={{ display: 'inline-flex', alignItems: 'center', gap: 1.25, p: 0, border: 0, bgcolor: 'transparent', color: 'text.primary', cursor: 'pointer', '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 4, borderRadius: .5 } }}>
          <Typography component="span" variant="h5" fontWeight={900} sx={{ lineHeight: 1 }}>Multi-grid</Typography>
          <Box component="span" sx={{ width: 10, height: 10, borderRadius: '50%', flexShrink: 0, transform: 'translateY(2.5px)', bgcolor: workerOnline ? 'success.main' : 'warning.main' }} />
        </Box>
      </Tooltip>
    </Box>
  </ClickAwayListener>;
}

function WorkingCoinTitle({ row, position }) {
  const priceMovePct = Number(position?.markPrice) > 0 ? positionPriceChangePct(position?.avgPrice, position.markPrice) : null;
  return <GridCoinTitle
    symbol={row.symbol}
    priceMovePct={priceMovePct}
    priceReference="average position price"
    startedAt={row.work_started_at}
    stoppedAt={row.stopped_at}
    startedLabel={row.work_started_at ? `Current cycle started: ${new Date(row.work_started_at).toLocaleString('en-US')}` : 'entry not confirmed yet'}
  >
    {row.stop_after_cycle && canChangeCyclePolicy(row) ? <Chip size="small" variant="outlined" color="warning" label="Last cycle" /> : null}
    {row.buy_paused ? <Chip size="small" color="warning" variant="outlined" label={row.buy_pause_origin === 'PROTECTION' ? (row.buy_pause_state === 'PAUSED' ? 'BUY frozen · position protection' : 'Position protection · cancelling BUY') : row.buy_pause_state === 'PAUSED' ? 'BUY on pause' : 'BUY paused · canceling orders'} /> : null}
    {row.status !== 'RUNNING' ? <Chip size="small" label={row.status === 'POSITION_ONLY' ? 'Position retained' : row.status === 'ENTERING' && row.entry_price != null ? 'Waiting to enter' : row.status} color={row.status === 'ERROR' ? 'error' : 'warning'} /> : null}
  </GridCoinTitle>;
}

function GridDownsideControl({ row, disabled, onSave, blockedReason = '', request = null }) {
  const [buffer, setBuffer] = useState(String(row.downside_profit_buffer_pct ?? 0));
  useEffect(() => setBuffer(String(row.downside_profit_buffer_pct ?? 0)), [row.downside_profit_buffer_pct]);
  // Demo only; '' for Live/legacy and default callers: server availability of a downside save on
  // the LATEST row (pending command for this coin, STOP_ALL/stop flag, run/coin status, missing fact). The ref
  // is updated during render, so a stale onChange/onBlur captured earlier re-checks the latest value. The
  // parent handlers re-check again (latest guard + latest row); the backend admission stays authoritative.
  const blockedReasonRef = useRef(blockedReason);
  blockedReasonRef.current = blockedReason;
  // Demo only; null for Live/legacy and default callers: per-coin original downside setting save of
  // the shared controller. While it is unresolved the switch AND the buffer are read-only (own edits blocked, so
  // a later refresh/recovery never overwrites a newer draft) and its recovery status/actions are shown here.
  // Latest values in refs: a stale/duplicate onChange/onBlur re-checks the latest request and saved row; an
  // immediate ref guard drops a second event of the SAME intent (double click / repeated blur) while the first
  // is in flight, so it never reaches the parent or creates a new UUID (no workspace busy is used).
  const requestRef = useRef(request);
  requestRef.current = request;
  const latestRowRef = useRef(row);
  latestRowRef.current = row;
  const pendingIntentRef = useRef(null);
  const unresolved = Boolean(request?.blocked);
  const locked = disabled || Boolean(blockedReason) || unresolved || row.status !== 'RUNNING';
  const save = (enabled, value) => {
    if (blockedReasonRef.current) return;
    if (!requestRef.current) { onSave(row, enabled, value); return; } // Live/legacy: unchanged
    if (requestRef.current.blocked) return;
    const intent = `${row.run_id}\n${row.cycle_generation}\n${row.downside_protection_revision}\n${enabled}\n${value}`;
    if (pendingIntentRef.current === intent) return;
    pendingIntentRef.current = intent;
    const release = () => { if (pendingIntentRef.current === intent) pendingIntentRef.current = null; };
    let pending;
    try { pending = onSave(row, enabled, value); } catch (error) { release(); throw error; }
    Promise.resolve(pending).finally(release);
  };
  // Demo: exact text comparison with the LATEST saved value (no Number); Live/legacy: unchanged comparison.
  const bufferChanged = () => (requestRef.current
    ? downsideBufferChanged(buffer, latestRowRef.current?.downside_profit_buffer_pct)
    : Number(buffer) !== Number(row.downside_profit_buffer_pct ?? 0));
  // Demo only, request !== null: an invalid draft is refused HERE, before the parent, with the
  // existing validation text next to the field (MUI error/helperText). The error belongs to the exact rejected
  // draft text: any edit hides it, so returning to the saved value (0.45 / 0,4500) shows no stale error and sends
  // nothing; a valid different value follows the existing blur/save path. It never touches the global notice
  // (server results/refusals/recovery stay as they are) and claims nothing about the server. Checked after the
  // existing blocked/unresolved guards so a stale handler stays silent. The parent keeps its own validation for
  // direct/stale callers. Live/legacy (request null): never set, exact prior flow (parent error notice).
  const [rejectedBuffer, setRejectedBuffer] = useState(null);
  useEffect(() => setRejectedBuffer(null), [row.run_id, row.cycle_generation, row.downside_profit_buffer_pct]);
  const demoDraftRefused = () => {
    if (!requestRef.current || blockedReasonRef.current || requestRef.current.blocked) return false;
    if (downsideBufferText(String(buffer ?? '')) != null) return false;
    setRejectedBuffer(buffer);
    return true;
  };
  const bufferInvalidShown = Boolean(request) && rejectedBuffer !== null && rejectedBuffer === buffer;
  return <Box sx={{ mt: 1.25 }}>
    {request?.recovery ? <GridSettingRecovery recovery={request.recovery} onCheck={request.check} onSeal={request.seal} /> : null}
    <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
      <FormControlLabel label="BUY grid exit protection" control={<Switch checked={Boolean(row.downside_protection_enabled)} disabled={locked} onChange={(event) => { if (!demoDraftRefused()) save(event.target.checked, buffer); }} />} />
      <TextField size="small" type="number" label="Profit buffer, % of budget" value={buffer} sx={{ width: 220 }} disabled={locked} onChange={(event) => { if (!requestRef.current?.blocked) setBuffer(event.target.value); }} onBlur={() => { if (!blockedReasonRef.current && !demoDraftRefused() && bufferChanged()) save(Boolean(row.downside_protection_enabled), buffer); }} inputProps={{ min: 0, max: 100, step: 'any' }}
        {...(bufferInvalidShown ? { error: true, helperText: DOWNSIDE_BUFFER_INVALID } : {})} />
    </Stack>
    {blockedReason ? <Alert severity="info" sx={{ my: 1 }}>{blockedReason}</Alert> : null}
    <Typography variant="caption" color="text.secondary">2 steps below the lower BUY - close the entire volume at once only with a positive result after expenses. 0% - any plus. The following cycles are allowed according to the specified limit.</Typography>
    {row.downside_protection_enabled ? <Typography variant="body2" color="text.secondary">{downsideProtectionStatus(row)}{row.downside_protection_state?.triggerPrice ? ` Threshold: ${formatPositionPrice(row.downside_protection_state.triggerPrice)} USDT.` : ''}</Typography> : null}
  </Box>;
}

function GridStrategyInfo({ row }) {
  const [open, setOpen] = useState(false);
  // read-only description; explicit modern automation controls take precedence over stale legacy flags.
  const { sections } = describeGridStrategy(row);
  return <>
    <GridStrategyBadge symbol={row.symbol} label={`LONG · ${gridSellStrategyLabel(row.sell_strategy)}`} onClick={() => setOpen(true)} />
    <Dialog open={open} onClose={() => setOpen(false)} fullWidth maxWidth="sm">
      <DialogTitle>Strategy · {row.symbol}</DialogTitle>
      <DialogContent dividers>
        <Typography fontWeight={800} sx={{ mb: 2 }}>{gridSellStrategyLabel(row.sell_strategy)}</Typography>
        <Stack spacing={2}>
          {sections.map((section) => <Box key={section.key}><Typography fontWeight={800} gutterBottom>{section.title}</Typography><Typography variant="body2" color="text.secondary">{section.text}</Typography>
            {section.details.map((detail) => <Typography key={detail} variant="body2" color="text.secondary" sx={{ mt: .75 }}>{detail}</Typography>)}
            {section.now ? <Typography variant="body2" sx={{ mt: .75 }} color={section.now.warning ? 'warning.main' : 'text.primary'}>Now: {section.now.message}</Typography> : null}
          </Box>)}
        </Stack>
      </DialogContent>
      <DialogActions><Button onClick={() => setOpen(false)}>Close</Button></DialogActions>
    </Dialog>
  </>;
}

function GridManagement({ row, tradingMode, positionState, stateError, disabled, liveBlocked, buyBusy, lifebuoyBlocked, onLifebuoy, onCycle, onAction, onBuyPause, onRestore, partialCloseDisabled, onPartialCloseDone, partialCloseRecovery = false }) {
  const [open, setOpen] = useState(false);
  // a failed current Grid state read (Demo) blocks only the STOP option, with the shared reason.
  const stopPositionReason = gridStopPositionReason(tradingMode, positionState, undefined, { stateError });
  const actions = [
    ...(row.status === 'POSITION_ONLY' ? [{ title: 'Restore Grid', text: 'Calculate the grid at the remaining position. Pairs are canceled after confirmation; The cycle history is saved.', icon: ReplayOutlinedIcon, color: 'success', blocked: disabled, action: () => onRestore(row) }] : []),
    ...(canChangeCyclePolicy(row) ? [{
      title: row.stop_after_cycle ? 'Continue cycles' : 'End after cycle',
      text: row.stop_after_cycle ? 'Allow further cycles within the specified limit.' : 'Allow the current cycle to complete; The next one will not start automatically.',
      icon: row.stop_after_cycle ? PlayArrowOutlinedIcon : PauseCircleOutlineOutlinedIcon,
      color: row.stop_after_cycle ? 'success' : 'secondary', blocked: disabled,
      action: () => onCycle(row.symbol, !row.stop_after_cycle),
    }] : []),
    ...gridLifecycleActions({
      positionState,
      keep: { blocked: disabled || row.status === 'POSITION_ONLY', ...(tradingMode === 'DEMO' && row.status === 'POSITION_ONLY' ? { text: 'The position is already retained without Grid cells. This action cannot be repeated.' } : {}), action: () => onAction('KEEP', row) },
      close: {
        blocked: disabled || Boolean(stopPositionReason), action: () => onAction('STOP', row),
        ...(row.status === 'ENTERING' && row.entry_price != null ? { text: 'Cancel the first entry limit order.' } : {}),
        ...(stopPositionReason ? { text: stopPositionReason } : {}),
      },
      closeTitle: row.status === 'ENTERING' && row.entry_price != null ? 'Cancel entry wait' : undefined,
    }),
    { title: 'Lifebuoy', icon: SupportOutlinedIcon, color: 'info',
      text: row.status === 'POSITION_ONLY' ? 'Buy on a dip and sell higher: BUY → SELL pairs for the kept position. The calculation is shown before launch.' : 'Available after “Keep position only”.',
      blocked: row.status !== 'POSITION_ONLY' || (lifebuoyBlocked && !row.lifebuoy_id), action: onLifebuoy },
    { title: 'Restart', text: 'Close the current position and calculate a new cycle from the fresh price. New entry is possible only after successful checks.', icon: ReplayOutlinedIcon, color: 'success', blocked: disabled || liveBlocked, action: () => onAction('RESTART', row) },
    ...(row.status === 'RUNNING' ? [{ title: buyPauseLabel(row), text: row.buy_paused ? 'Resume BUY orders after confirmation. SELL and TP/SL remain active.' : 'Cancel open BUY orders and prohibit new purchases. SELL and TP/SL continue to work.', icon: row.buy_paused ? PlayArrowOutlinedIcon : PauseCircleOutlineOutlinedIcon, color: row.buy_paused ? 'success' : 'warning', blocked: disabled || buyBusy || row.buy_pause_state === 'PAUSING' || (row.buy_paused && liveBlocked), action: () => onBuyPause(row) }] : []),
  ];
  return <GridManagementMenu symbol={row.symbol} open={open} onOpen={() => setOpen(true)} onClose={() => setOpen(false)} actions={actions}
    notice={disabled ? <Alert severity="info">Management is temporarily unavailable: wait for the current grid operation to complete.</Alert> : stopPositionReason ? <Alert severity="warning">{stopPositionReason}</Alert> : null}
    footer={liveBlocked ? <Typography variant="caption">The new Live entry is currently unavailable; restarts and resumption of purchases are limited.</Typography> : null}>
    {/* a Demo-only own pending PARTIAL_CLOSE re-opens the existing entry read-only (no new quote/Apply). */}
    {/* Demo-only remount when the confirmed owner/cycle changes for the same symbol; drops stale quote/modal/late responses. */}
    <PartialPositionClose key={tradingMode === 'DEMO' ? JSON.stringify(['grid-long', row.run_id == null ? null : String(row.run_id), row.cycle_generation == null ? null : String(row.cycle_generation)]) : undefined}
      trigger="management" symbol={row.symbol} disabled={(disabled && !partialCloseRecovery) || partialCloseDisabled} onDone={onPartialCloseDone} {...(partialCloseRecovery ? { recoveryOnly: true } : {})} />
  </GridManagementMenu>;
}

function WorkingCoinFacts({ row, position, positionLoading = false, exchange, positionControls }) {
  const [marginInfoOpen, setMarginInfoOpen] = useState(false);
  const [resultInfoOpen, setResultInfoOpen] = useState(false);
  const protection = positionProtectionSnapshot(position);
  const margin = positionMarginSnapshot(position);
  const expectedMarginSource = exchange === 'BINANCE' ? 'BINANCE_ISOLATED_WALLET'
    : exchange === 'BYBIT' ? 'BYBIT_POSITION_IM' : '';
  const marginInfoUnconfirmed = positionLoading || !expectedMarginSource
    || !['ISOLATED_MARGIN', 'REGULAR_MARGIN'].includes(margin.mode)
    || (margin.isolated && (!margin.allocated || margin.source !== expectedMarginSource));
  const markPrice = Number(position?.markPrice);
  const positionEntryPrice = Number(position?.avgPrice);
  const positionMovePct = Number.isFinite(markPrice) && markPrice > 0
    ? positionPriceChangePct(positionEntryPrice, markPrice) : null;
  const positionMoveColor = positionMovePct == null || positionMovePct === 0 ? 'text.primary' : positionMovePct > 0 ? 'success.main' : 'error.main';
  const unrealisedPnl = Number(position?.unrealisedPnl);
  const unrealisedColor = !Number.isFinite(unrealisedPnl) || unrealisedPnl === 0 ? 'text.primary' : unrealisedPnl > 0 ? 'success.main' : 'error.main';
  const takeProfit = Number(row.take_profit_price) > 0 ? formatPositionPrice(row.take_profit_price) : '—';
  const stopLoss = protection.stopLoss ? formatPositionPrice(protection.stopLoss) : '—';
  const allocatedMargin = positionLoading
    ? <Skeleton width={90} />
    : margin.isolated && margin.allocated
      ? `${money2(margin.allocated)} ${margin.asset}`
      : margin.mode === 'REGULAR_MARGIN' ? 'Cross · no separate wallet' : '—';
  const marginLabel = margin.source === 'BYBIT_POSITION_IM' ? 'Position margin now' : 'Current isolated wallet';
  const marginNote = marginInfoUnconfirmed ? '' : margin.source === 'BYBIT_POSITION_IM'
    ? 'Bybit positionIM - current position margin according to exchange data. Bybit does not transmit a separate minimum without added margin: it cannot be obtained by subtracting historical top-ups. Below are the saved top-ups via CoinHelm. The history of additions directly on Bybit is not available here; "No API data" does not mean zero. The budget and replenishments are not added to the current margin again.'
    : '“Add Margin” increases the isolated wallet of the position. The position size does not change.';
  const autoMarginFacts = row.auto_margin_enabled || Number(row.auto_margin_added_usdt) > 0
    ? [['Automatic margin top-up for protection', row.auto_margin_unconfirmed ? 'Requires reconciliation' : `+${money2(row.auto_margin_added_usdt ?? 0)} USDT`]] : [];
  const marginAdditionFacts = exchange === 'BINANCE' ? [
    ['Additionally via CoinHelm', `+${money2(row.coinhelm_margin_added_usdt ?? row.manual_margin_added_usdt ?? 0)} USDT`],
    ['Additionally directly on Binance', row.margin_additions_confirmed ? `+${money2(row.external_margin_added_usdt)} USDT` : '—'],
  ] : [
    ['Added via CoinHelm', `+${money2(row.manual_margin_added_usdt ?? 0)} USDT`],
    ['Added directly to Bybit', 'No API data'],
    ['Total added to Bybit', 'No API data'],
  ];
  marginAdditionFacts.push(...autoMarginFacts);
  if (Number(row.restoration_margin_added_usdt) > 0) marginAdditionFacts.push(['Grid restoration', `+${money2(row.restoration_margin_added_usdt)} USDT`]);
  if (Number(row.reseed_margin_added_usdt) > 0) marginAdditionFacts.push(['SELL reseed', `+${money2(row.reseed_margin_added_usdt)} USDT`]);
  const openBuyMargin = position?.openOrderInitialMargin;
  const confirmedBuyMargin = openBuyMargin != null && openBuyMargin !== ''
    && Number.isFinite(Number(openBuyMargin)) && Number(openBuyMargin) >= 0;
  const transfers = Array.isArray(row.margin_transfer_history) ? row.margin_transfer_history : [];
  const marginHistory = (
    <Box sx={{ mt: 1.5 }}>
      <Typography variant="subtitle2" fontWeight={800}>Margin transfer history</Typography>
      <Typography variant="caption" color="text.secondary">Top-ups via CoinHelm for the current cycle. The history of direct transfers on the exchange is not included here.</Typography>
      {transfers.length ? <Stack spacing={1} sx={{ mt: 1 }}>
        {transfers.map((transfer) => <Box key={`${transfer.kind}-${transfer.id}`}>
          <Typography variant="caption" color="text.secondary">{new Date(transfer.occurred_at).toLocaleString('en-US')} · {transfer.kind === 'AUTO_PROTECTION' ? 'Automatic margin top-up for protection' : transfer.kind === 'RESTORATION' ? 'Grid restoration' : 'Margin top-up via CoinHelm · method for calculating the amount is not saved'}</Typography>
          <Typography fontWeight={800}>+{money2(transfer.amount_usdt)} USDT</Typography>
          <Typography variant="caption" color="text.secondary">{transfer.status === 'ACCEPTED' ? 'Accepted by the exchange · awaiting reconciliation' : 'Done'}</Typography>
        </Box>)}
      </Stack> : <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>There are no saved top-ups via CoinHelm for this cycle.</Typography>}
      {exchange === 'BINANCE' && row.budget_margin_enabled ? <>
      <Typography variant="caption" display="block" sx={{ mt: 1 }}>Turnover of automatic transfers</Typography>
      <Typography fontWeight={800}>{['CONFIRMED', 'NOT_REQUIRED'].includes(row.budget_margin_allocation?.status) && Number(row.budget_margin_allocation?.amount_usdt) > 0
        ? `${money2(row.budget_margin_allocation.amount_usdt)} USDT`
        : row.budget_margin_allocation?.status === 'NOT_REQUIRED' ? 'No transfer was needed'
        : 'Awaiting reconciliation'}</Typography>
      <Typography variant="caption" color="text.secondary">The same money can be transferred repeatedly. This is turnover per cycle, not additional investments or current margin.</Typography>
      </> : null}
    </Box>
  );
  const accounting = currentGridAccounting(row);
  const economics = gridEconomicsValues(row);
  const pnlColor = (value) => value != null && Number(value) > 0 ? 'success.main' : value != null && Number(value) < 0 ? 'error.main' : 'text.primary';
  const exchangeNet = exchange === 'BINANCE' ? row.net_pnl_market_usdt : row.net_pnl_usdt;
  const resultStatus = exchange === 'BINANCE' ? row.market_pnl_status : row.pnl_breakdown_status;
  const gridFacts = [
    [exchange === 'BINANCE' ? 'Exchange closing fills · NET at current market valuation' : 'Exchange closing fills · NET', signedMoney2(exchangeNet), pnlColor(exchangeNet)],
    ...(['LOADING', 'REFRESHING', 'INCOMPLETE'].includes(resultStatus)
      ? [['Update result', resultStatus === 'INCOMPLETE' ? 'The exchange has not yet confirmed all closures and fees.' : 'Reconciling new closing fills with the exchange…']] : []),
    ...gridMarkRows(economics, signedMoney2, pnlColor),
  ];
  const groups = [
    ['GRID prices', positionPriceFacts({mark:positionLoading ? null : markPrice,
      average:positionLoading ? null : positionEntryPrice, side:position?.side || 'Buy'})
      .map(([label,value,color])=>[label,positionLoading ? <Skeleton width={90} /> : value,color]),
      'Mark Price is the current market valuation of the exchange. The average price of a position is the average price of the remaining open volume according to the exchange data. Deviation = (Mark − average price) / average price × 100%. This is price movement, without leverage and fees.'],
    ['Result', [
      ...gridFacts,
      ['Unrealized position PnL', positionLoading ? <Skeleton width={90} /> : position ? `${money2(position.unrealisedPnl)} USDT` : '—', unrealisedColor],
      ['Open position quantity', positionLoading ? <Skeleton width={90} /> : position?.size != null && String(position.size).trim() !== '' && Number.isFinite(Number(position.size)) ? `${money(Math.abs(Number(position.size)), 8)} ${coinName(row.symbol)}` : '—'],
    ], `Exchange closing PnL is the realized result for the closed quantity, after fees, according to exchange accounting. The cycle total includes all cycle fills and fees, funding and the remaining quantity valued at the specified Mark. Future exit fees and slippage are excluded. Unconfirmed values are never replaced with zero.`],
    ['Grid parameters', [
      [row.buy_trailing_floor ? 'Original range' : 'Range', row.buy_trailing_floor ? <Tooltip title={`Lowest BUY after shifting: ${money(row.buy_trailing_floor, 8)} USDT`} describeChild><Box component="span" tabIndex={0} sx={{ '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 2 } }}>{money(row.lower_price, 8) === '—' || money(row.upper_price, 8) === '—' ? '—' : <>{money(row.lower_price, 8)} — {money(row.upper_price, 8)} USDT</>} <InfoOutlinedIcon sx={{ fontSize: 16, color: 'text.secondary', verticalAlign: 'middle' }} /></Box></Tooltip> : money(row.lower_price, 8) === '—' || money(row.upper_price, 8) === '—' ? '—' : `${money(row.lower_price, 8)} — ${money(row.upper_price, 8)} USDT`],
      ['Step', `${money(row.step_pct, 4)}%`],
      ['Cell quantity', <Tooltip title="The stored volume of one cell of the current cycle. Partial SELL orders may have a different volume." describeChild><Box component="span" tabIndex={0} sx={{ display: 'inline-flex', alignItems: 'center', gap: .5, '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 2 } }}>{Number(row.quantity_per_cell) > 0 ? money(row.quantity_per_cell, 8) : '—'} {row.symbol.replace(/USDT$/, '')}<InfoOutlinedIcon sx={{ fontSize: 16, color: 'text.secondary' }} /></Box></Tooltip>],
      ['Cycle', workingCycleProgress(row)],
      ['Closed cells', (typeof row.completed_cells === 'number' || typeof row.completed_cells === 'string') && String(row.completed_cells).trim() !== '' && Number.isFinite(Number(row.completed_cells)) ? row.completed_cells : '—'],
    ]],
    ['Margin', [
      ['Distance to liquidation', positionLoading ? <Skeleton width={90} /> : formatLiquidationDistance(positionLiquidationDistancePct(position || {})).replace(/^Distance to liquidation:? /, ''), isLiquidationWarning(position || {}) ? 'error.main' : 'text.primary'],
      ['Grid budget per cycle', `${money2(row.investment_usdt)} USDT`],
      ...((row.reserve_first || {}).policy==='RESERVE_THEN_EQUAL_SIDES_V1' ? directedBudgetFacts({budgetSplit:row.reserve_first},'LONG') : []),
      [marginLabel, allocatedMargin],
      [exchange === 'BINANCE' && margin.isolated ? 'Of these, the minimum for the position' : 'Current position requirement', positionLoading ? <Skeleton width={90} /> : margin.required ? `${money2(margin.required)} ${margin.asset}` : margin.source === 'BYBIT_POSITION_IM' ? 'No API data' : '—'],
      ...(exchange === 'BINANCE' ? [
        ['Collateral for open BUY orders', positionLoading ? <Skeleton width={90} /> : confirmedBuyMargin ? `${money2(openBuyMargin)} ${margin.asset}` : '—'],
      ] : []),
    ], `${exchange === 'BINANCE' && margin.isolated ? 'The budget is the amount allocated to the cycle. The current isolated wallet already includes the minimum required for the position; these two amounts must not be added together. Collateral for open BUY orders covers orders accepted by the exchange and is held separately from the isolated wallet. Additional capital includes only manual margin top-ups above the budget, without counting repeated automatic transfers. The reserve for future orders and fees is separate from collateral for open BUY orders.' : 'The Grid budget sets the size of the entire grid and is not equal to the current position wallet.'} ${marginNote}`],
    ['Protection', [
      ['Take Profit', <Stack direction="row" spacing={.5} alignItems="center"><Box component="span">{positionLoading ? <Skeleton width={90} /> : takeProfit === '—' ? '—' : `${takeProfit} USDT`}</Box><TakeProfitEdit symbol={row.symbol} positionControls={positionControls} /></Stack>],
      ...(row.status === 'POSITION_ONLY' && row.retained_native_tp_enabled ? [['TP confirmation', row.native_tp_state?.status === 'OPEN' ? 'The order was confirmed at last reconciliation' : 'Exchange order not confirmed']] : []),
      ['Stop Loss', positionLoading ? <Skeleton width={90} /> : stopLoss === '—' ? '—' : `${stopLoss} USDT`],
      ['Auto margin', <GridProtectionLink symbol={row.symbol} value={autoMarginStatus(row).label}
        color={row.auto_margin_enabled ? 'text.primary' : 'error.main'} onClick={() => positionControls.open('PROTECTION')} />],
      ['BUY grid exit protection', <GridProtectionLink symbol={row.symbol} title="Protection settings below the BUY grid"
        value={row.downside_protection_enabled ? `2 steps · reserve ${money(row.downside_profit_buffer_pct ?? 0, 4)}%` : 'Off'}
        color={row.downside_protection_enabled ? 'text.primary' : 'error.main'} onClick={() => positionControls.open('PROTECTION')} />],
    ]],
  ];

  return <><GridFactColumns symbol={row.symbol} groups={groups}
    renderExtraActions={group => <GridFactSettingsButton group={group} symbol={row.symbol} onOpen={positionControls.open} />}
    onInfo={{ Margin: () => setMarginInfoOpen(true), Result: () => setResultInfoOpen(true) }} />
    <Dialog open={resultInfoOpen} onClose={() => setResultInfoOpen(false)} fullWidth maxWidth="sm">
      <DialogTitle>Result details · {row.symbol}</DialogTitle>
      <DialogContent dividers><Stack spacing={2}>
        <Typography variant="body2">Exchange closures include regular SELL orders and executed SELL orders of Lifebuoy pairs of this cycle, including unprofitable ones, according to the exact ID and exchange data after fees.</Typography>
        <Box><Typography variant="caption" color="text.secondary">Cycle funding</Typography><Typography fontWeight={900} color={pnlColor(economics.funding)}>{signedMoney2(economics.funding)}</Typography></Box>
        <Box><Typography variant="caption" color="text.secondary">Actual cycle fees</Typography><Typography fontWeight={900}>{economics.fees == null ? 'Unconfirmed' : `${money2(economics.fees)} USDT`}</Typography></Box>
        {accounting?.feeMarks?.BNB ? <Typography variant="caption" color="text.secondary">BNB fees are based on the current Mark BNB/USDT {formatPositionPrice(accounting.feeMarks.BNB.price)}.</Typography> : null}
        {gridEconomicsMessages(accounting).map(message => <Typography key={message} variant="body2" color="text.secondary">{message}</Typography>)}
        <Box><Typography variant="caption" color="text.secondary">NET completed Lifebuoy pairs before funding</Typography><Typography fontWeight={900} color={pnlColor(row.lifebuoyTotals?.net)}>{signedMoneyPrecise(row.lifebuoyTotals?.net)}</Typography>
          <Typography variant="body2" color="text.secondary">{row.lifebuoyHistoryUnavailable ? 'Pair history is not available or updating.' : `Completed: ${row.lifebuoyTotals?.completed ?? 0} · In progress: ${row.lifebuoyTotals?.pending ?? 0} · Reconciliation required: ${row.lifebuoyTotals?.unknown ?? 0}`}</Typography>
        </Box>
        <Typography variant="body2" color="text.secondary">Pair NET uses the pair's own purchase price. Exchange PnL for the sale uses the average position price and can therefore be negative even when the pair is profitable. These results must not be added together.</Typography>
        <Typography variant="body2" color="text.secondary">{groups.find(([title]) => title === 'Result')?.[2]}</Typography>
      </Stack></DialogContent>
      <DialogActions><Button onClick={() => setResultInfoOpen(false)}>Close</Button></DialogActions>
    </Dialog>
    <Dialog open={marginInfoOpen} onClose={() => setMarginInfoOpen(false)} fullWidth maxWidth="sm">
      <DialogTitle>Margin details · {row.symbol}</DialogTitle>
      <DialogContent dividers>
        {marginInfoUnconfirmed ? <Alert severity="info" sx={{ mb: 2 }}>The exchange has not confirmed the current margin. Saved top-up history is available, but does not confirm the current margin.</Alert> : null}
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>{groups.find(([title]) => title === 'Margin')?.[2]}</Typography>
        <Stack spacing={1.5}>
          {marginAdditionFacts.map(([label, value]) => <Box key={label}><Typography variant="caption" color="text.secondary" display="block">{label}</Typography><Typography fontWeight={900}>{value}</Typography></Box>)}
        </Stack>
        {marginHistory}
      </DialogContent>
      <DialogActions><Button onClick={() => setMarginInfoOpen(false)}>Close</Button></DialogActions>
    </Dialog>
  </>;
}

function PositionControls({ symbol, position, positionOnly, disabled, onDone, onNotice, row, onAutoMargin, onDownside, settingsDisabled, protectionRequest = null, tradingMode, positionState, autoMarginRequest = null, downsideRequest = null, buyStreakRequest = null, onConfirmedAutomation, latestAutomationRow, automationRequest = null, children }) {
  disabled = disabled || isTerminalGridStatus(row?.status);
  const { api, accountId } = useAccount();
  // Demo TP/SL editing requires a confirmed OPEN owned position. The ref is updated during
  // render (like keepReturnGateRef) so async quote results compare against the latest context at once.
  // Non-Demo: fixed context, empty reason — legacy behaviour.
  // Demo: the existing operation lock (disabled/settingsDisabled) is part of the context too, so BUSY
  // invalidates an earlier quote and direct callbacks are refused while it lasts (no new message).
  const protectionGuardRef = useRef(null);
  protectionGuardRef.current = gridProtectionGuardStep(protectionGuardRef.current, {
    tradingMode, accountId, symbol, runId: row?.run_id, cycleGeneration: row?.cycle_generation, positionState,
    blocked: Boolean(disabled || settingsDisabled),
  });
  const protectionReason = protectionGuardRef.current.reason;
  const protectionEpoch = protectionGuardRef.current.epoch;
  // Callback admission for TP/SL edits (Demo: position reason or operation lock; Live: never).
  const protectionLocked = () => Boolean(protectionGuardRef.current.reason || protectionGuardRef.current.blocked);
  // Design choice (gear opens a view-only window with an explanation): in Demo the general
  // protection-window settings (auto-margin, downside, BUY streak, automation) are read-only under the
  // same guard. Callbacks re-check the LATEST guard, so a stale handler (e.g. downside onBlur after data
  // loss) cannot send. Live: always false, legacy behaviour. Margin/PARAMETERS dialogs are not affected.
  const protectionSettingsReadOnly = gridProtectionSettingsReadOnly(protectionGuardRef.current);
  const settingsReadOnlyNow = () => gridProtectionSettingsReadOnly(protectionGuardRef.current);
  // Demo only; Live: always '' = legacy: the margin window (manual add + return) reuses the SAME
  // availability context as TP/SL (account/coin/run/cycle/position state/operation lock, epoch above) but with
  // its own margin-specific explanation. The window still opens (view, status, history, read-only recovery of
  // an earlier return); new quotes, confirmations and transfers need a confirmed OPEN position and no lock.
  // Latest value in a ref (updated during render) so stale callbacks re-check it. Local literals on purpose
  // (texts stay in this slice; imports only the pure gridMarginGuardStep helper). No amount, threshold,
  // default or payload is decided here.
  const MARGIN_FLAT_REASON = 'The margin window is view-only. The Grid position on the exchange is closed (size 0): margin cannot be added or returned while there is no open position.';
  const MARGIN_UNCONFIRMED_REASON = 'The margin window is view-only. The open Grid position is not confirmed by exchange data: margin can be added or returned after positions load successfully.';
  const MARGIN_BUSY_REASON = 'The margin window is view-only. Margin can be added or returned once the current Grid operation finishes.';
  // Demo only; Live: never consulted: adding or returning margin also needs the native position margin
  // mode to be exactly ISOLATED_MARGIN (position.marginMode from the dashboard). Cross, Portfolio and a missing /
  // unrecognised mode are refused with their own explanation. The existing position/lock reasons keep priority and
  // their texts. The server's authoritative Isolated check before a margin quote/transfer is unchanged.
  const MARGIN_CROSS_REASON = 'The margin window is view-only. The exchange reports Cross margin mode for this Grid position: margin can be added or returned only for a position in Isolated mode.';
  const MARGIN_PORTFOLIO_REASON = 'The margin window is view-only. The exchange reports Portfolio margin mode for this Grid position: margin can be added or returned only for a position in Isolated mode.';
  const MARGIN_MODE_UNCONFIRMED_REASON = 'The margin window is view-only. The exchange has not confirmed Isolated mode for this Grid position: margin can be added or returned once exchange data confirms Isolated.';
  // margin availability epoch = protection epoch + margin mode kind (gridMarginGuardStep). Used by every
  // margin callback, accepted margin quote and the GridMarginReturn availability below, so a mode change (also
  // Isolated → Cross → Isolated) makes earlier margin quotes/callbacks stale exactly like a position change.
  const marginGuardRef = useRef(null);
  marginGuardRef.current = gridMarginGuardStep(marginGuardRef.current, protectionGuardRef.current, position?.marginMode);
  const marginEpoch = marginGuardRef.current.epoch;
  const marginModeKind = marginGuardRef.current.modeKind;
  const marginReasonRef = useRef('');
  marginReasonRef.current = !protectionGuardRef.current.demo ? ''
    : positionState === 'FLAT' ? MARGIN_FLAT_REASON
      : positionState !== 'OPEN' ? MARGIN_UNCONFIRMED_REASON
        : protectionGuardRef.current.blocked ? MARGIN_BUSY_REASON
          : marginModeKind === 'ISOLATED' ? ''
            : marginModeKind === 'CROSS' ? MARGIN_CROSS_REASON
              : marginModeKind === 'PORTFOLIO' ? MARGIN_PORTFOLIO_REASON : MARGIN_MODE_UNCONFIRMED_REASON;
  const marginReason = marginReasonRef.current;
  const marginMountedRef = useRef(true);
  useEffect(() => { marginMountedRef.current = true; return () => { marginMountedRef.current = false; }; }, []);
  // Demo: latest margin unavailability (reason or unmounted editor). Live: never.
  // also refused when the callback belongs to an older render whose availability epoch differs
  // from the latest one (account/run/cycle/position/lock change, including recovered OPEN → FLAT → OPEN ABA).
  // likewise for the margin epoch (adds the native margin mode, e.g. Isolated → Cross → Isolated).
  // `protectionEpoch`/`marginEpoch` are captured by this render; the current render's callbacks are unaffected.
  const marginRefused = () => protectionGuardRef.current.demo && (Boolean(marginReasonRef.current) || !marginMountedRef.current
    || protectionEpoch !== protectionGuardRef.current.epoch || marginEpoch !== marginGuardRef.current.epoch);
  // Demo only: server-computed availability of an auto-margin save on the LATEST row (pending
  // command for this coin, STOP_ALL/stop flag, run/target status). Only the auto-margin switch is affected;
  // the ref is updated during render so a stale handler re-checks the latest row. Live: always ''.
  const autoMarginReasonRef = useRef('');
  autoMarginReasonRef.current = gridAutoMarginBlockedReason(tradingMode, row);
  const autoMarginReason = autoMarginReasonRef.current;
  // Demo only: an unresolved original setting save of THIS coin keeps only the auto-margin switch
  // read-only (status + read-only check / explicit seal shown next to it). Latest value in a ref, so a stale
  // handler re-checks it. Default null (Live/legacy consumers): no effect.
  const autoMarginRequestRef = useRef(null);
  autoMarginRequestRef.current = autoMarginRequest;
  const autoMarginUnresolved = Boolean(autoMarginRequest?.blocked);
  const guardedAutoMargin = (targetRow, value) => (settingsReadOnlyNow() || autoMarginReasonRef.current || autoMarginRequestRef.current?.blocked ? false : onAutoMargin(targetRow, value));
  // Demo only: server availability of a BUY-streak limit save on this row (same reader). Only the
  // BUY-streak field and Save are affected; GridBuyStreakControl keeps the latest value in its own ref and
  // re-checks it in save(). Live: always ''.
  const buyStreakReason = gridBuyStreakBlockedReason(tradingMode, row);
  // Demo only: this coin's entry of the shared BUY-streak original-save controller ({ blocked,
  // recovery, check, seal, save }). The guarded callback re-checks the LATEST window guard, readiness reason and
  // unresolved original before handing the explicit intent to the parent (no direct PUT). Default null
  // (Live/legacy consumers): GridBuyStreakControl keeps its prior direct save and the callback is unused.
  const buyStreakReasonRef = useRef('');
  buyStreakReasonRef.current = buyStreakReason;
  const buyStreakRequestRef = useRef(null);
  buyStreakRequestRef.current = buyStreakRequest;
  const guardedBuyStreak = (targetRow, limit) => (settingsReadOnlyNow() || buyStreakReasonRef.current
    || !buyStreakRequestRef.current || buyStreakRequestRef.current.blocked ? false : buyStreakRequestRef.current.save(targetRow, limit));
  // Demo only: server availability of a downside save on the LATEST row (same reader as above).
  // Only the downside switch and profit buffer are affected; Live: always ''.
  const downsideReasonRef = useRef('');
  downsideReasonRef.current = gridDownsideBlockedReason(tradingMode, row);
  const downsideReason = downsideReasonRef.current;
  // Demo only: an unresolved original downside setting save of THIS coin keeps the downside switch
  // and profit buffer read-only (status + read-only check / explicit seal shown in GridDownsideControl). Latest
  // value in a ref, so a stale handler re-checks it. Default null (Live/legacy consumers): no effect.
  const downsideRequestRef = useRef(null);
  downsideRequestRef.current = downsideRequest;
  const guardedDownside = (targetRow, enabled, buffer) => (settingsReadOnlyNow() || downsideReasonRef.current || downsideRequestRef.current?.blocked ? undefined : onDownside(targetRow, enabled, buffer));
  // Demo only: server availability of an automation-controls save on THIS coin's latest row (same
  // reader; missing fact / not RUNNING / controls not loaded = explicit safe block). Only this coin's automation
  // switches are affected; GridAutomationControls re-checks it (and the workspace's shared current row via
  // `latestAutomationRow`) at click time and before every busy retry. Live: always '' and no new props are used.
  const automationReason = gridAutomationBlockedReason(tradingMode, row);
  const protectionQuoteEpochRef = useRef(null);
  // Demo only: this coin's entry of the shared automation original-save controller ({ blocked,
  // recovery, check, seal, save }). The child hands an explicit change to `save`; this guarded copy re-checks the
  // LATEST window guard and the latest unresolved original before reaching the parent (no direct PUT). Default null
  // (Live/legacy consumers): the child keeps its unchanged direct save.
  const automationRequestRef = useRef(null);
  automationRequestRef.current = automationRequest;
  const guardedAutomationRequest = tradingMode === 'DEMO' && automationRequest ? {
    ...automationRequest,
    save: (targetRow, control, enabled, options) => (settingsReadOnlyNow() || !automationRequestRef.current
      || automationRequestRef.current.blocked ? false : automationRequestRef.current.save(targetRow, control, enabled, options)),
  } : null;
  // (Demo quote lifecycle of BOTH quote modes, PROTECTION and MARGIN; Live keeps legacy
  // admission, the bookkeeping below is inert there). The refs keep their original names but are shared.
  // Draft revision: bumped by every explicit TP/SL edit, clear-SL, suggested-TP insertion, margin amount
  // edit, editor open/close/mode switch/KEEP handoff and command completion. Request sequence: bumped by
  // every Check/Calculate. Accepted: the exact quote object accepted for that revision/sequence.
  // Callbacks of this render capture `protectionDraftRevision`.
  // A submitted command is tracked separately (applyingRef/protectionSubmitRef) so draft invalidation
  // never cancels or replays it. Nothing here enters an API payload.
  const protectionDraftRevRef = useRef(0);
  const protectionRequestSeqRef = useRef(0);
  const protectionAcceptedRef = useRef(null);
  const protectionSubmitRef = useRef(false);
  const applyingRef = useRef(false);
  const [, setProtectionDraftRevision] = useState(0);
  const protectionDraftRevision = protectionDraftRevRef.current;
  // restored-DONE editor seed (Demo recovery only; refs only, inert on Live). Per-field counters of
  // explicit TP/SL edits; `EditBase` = counters when an awaited post-proof refresh started; `Reseed` = one-shot
  // seed of the SAME context applied after the refreshed render. Editor seeding sites restart both.
  const protectionFieldEditsRef = useRef({ takeProfit: 0, stopLoss: 0 });
  const protectionEditBaseRef = useRef(null);
  const protectionReseedRef = useRef(null);
  const restartProtectionReseed = () => {
    protectionReseedRef.current = null;
    if (protectionEditBaseRef.current) protectionEditBaseRef.current = { ...protectionFieldEditsRef.current };
  };
  const touchProtectionDraft = () => {
    protectionDraftRevRef.current += 1;
    protectionAcceptedRef.current = null;
    setProtectionDraftRevision(protectionDraftRevRef.current);
  };
  const protectionQuoteAdmitted = (candidate) => !protectionGuardRef.current.demo || gridProtectionQuoteAdmitted(
    protectionAcceptedRef.current, candidate, protectionDraftRevRef.current, protectionRequestSeqRef.current);
  // Demo margin: additionally bound to the availability epoch recorded when the quote was accepted
  // and to the LATEST margin availability. A quote of an older epoch (position/lock/context change, also
  // OPEN → FLAT → OPEN) stays stale after recovery; a new explicit Calculate is required. Live: legacy.
  // and to the margin epoch recorded at acceptance (native margin mode change, incl. ABA, is stale too).
  const marginQuoteAdmitted = (candidate) => protectionQuoteAdmitted(candidate) && (!protectionGuardRef.current.demo
    || (!marginRefused() && protectionAcceptedRef.current?.epoch === protectionGuardRef.current.epoch
      && protectionAcceptedRef.current?.marginEpoch === marginGuardRef.current.epoch));
  const operations = useGridOperations();
  const [mode, setModeState] = useState('');
  // latest editor lifetime ({ mode, life }), UI bookkeeping only (never sent). `life` changes whenever
  // the shown editor changes (open/close/switch/KEEP handoff), synchronously in setMode and as a render backstop,
  // so an async margin result can tell whether the margin editor that sent its original is still the one shown.
  const editorLifeRef = useRef(null);
  if (!editorLifeRef.current) editorLifeRef.current = { mode: '', life: 0 };
  if (editorLifeRef.current.mode !== mode) editorLifeRef.current = { mode, life: editorLifeRef.current.life + 1 };
  const setMode = (next) => {
    if (editorLifeRef.current.mode !== next) editorLifeRef.current = { mode: next, life: editorLifeRef.current.life + 1 };
    setModeState(next);
  };
  const [amount, setAmount] = useState('');
  const [tp, setTp] = useState('');
  const [sl, setSl] = useState('');
  const [quote, setQuote] = useState(null);
  const [tpSuggestion, setTpSuggestion] = useState(null);
  const [tpSuggestionError, setTpSuggestionError] = useState('');
  const [tpSuggestionLoading, setTpSuggestionLoading] = useState(false);
  const [error, setError] = useState('');
  const [commandId, setCommandId] = useState(null);
  const [confirmApply, setConfirmApply] = useState(false);
  // (Demo final confirmation of BOTH quote modes, MARGIN and TP/SL; Live keeps the legacy boolean and
  // callbacks). In Demo `confirmApply` holds the id of the explicitly opened confirmation session
  // (gridConfirmationSessions, in-memory UI bookkeeping, never sent). Every place that closes the final
  // confirmation also revokes its session synchronously, so a captured onConfirm of a cancelled/closed/older
  // session sends nothing — also after a fresh explicit reopen of the same still-valid preview. The context the
  // consent was given for (account, coin, mode, quote object, draft revision, latest Check, availability epoch and,
  // for MARGIN only, the margin epoch) is re-checked at render and at claim time. An already submitted command,
  // its polling and the TP/SL original identity/recovery are not touched by any of this.
  const confirmSessionsRef = useRef(null);
  if (!confirmSessionsRef.current) confirmSessionsRef.current = gridConfirmationSessions();
  const closeConfirmation = () => { confirmSessionsRef.current.revoke(); setConfirmApply(false); };
  const confirmationContext = () => [accountId, symbol, mode, quote, protectionDraftRevRef.current, protectionRequestSeqRef.current,
    protectionGuardRef.current.epoch, mode === 'MARGIN' ? marginGuardRef.current.epoch : null];
  useEffect(() => () => { confirmSessionsRef.current.revoke(); }, []);
  const applying = commandId != null;
  applyingRef.current = applying;
  // (Demo TP/SL only; Live: inert). The exact reviewed change is stored per account+coin
  // BEFORE its POST. `recovery` = an original whose response was not received or that outlived this
  // editor/page/account view; it is resolved ONLY by the read-only lookup of the same request and is
  // never sent again. `submittedProtectionRef` = the original tracked by the direct command polling.
  const protectionStorage = () => window.localStorage;
  const demoProtection = tradingMode === 'DEMO';
  const [recovery, setRecovery] = useState(null);
  const [recoveryState, setRecoveryState] = useState('');
  const [recoveryNoticeHidden, setRecoveryNoticeHidden] = useState('');
  const [sealing, setSealing] = useState(false);
  const recoveryRef = useRef(null);
  recoveryRef.current = recovery;
  const recoveryBlockRef = useRef(false);
  recoveryBlockRef.current = Boolean(recovery) || recoveryState === 'UNREADABLE';
  const recoveryBlocked = recoveryBlockRef.current;
  const submittedProtectionRef = useRef(null);
  const sealingRef = useRef(false);
  const protectionContextRef = useRef(null);
  protectionContextRef.current = { accountId, symbol, runId: row?.run_id, cycleGeneration: row?.cycle_generation };
  // (Demo ordinary LONG manual ADD_MARGIN only; Live: inert). Same lifecycle as the TP/SL
  // original above, in its own per account+coin slot: the exact reviewed top-up is stored BEFORE its POST;
  // `marginRecovery` = an original whose result is not proved yet (lost/failed response, ERROR, reload,
  // account return). It is resolved ONLY by the read-only lookup of the same request, never sent again, and
  // blocks only this coin's add-margin controls. `submittedMarginRef` = the original under direct command polling.
  const [marginRecovery, setMarginRecovery] = useState(null);
  const [marginRecoveryState, setMarginRecoveryState] = useState('');
  const [marginSealing, setMarginSealing] = useState(false);
  const [marginNoticeHidden, setMarginNoticeHidden] = useState('');
  const marginRecoveryRef = useRef(null);
  marginRecoveryRef.current = marginRecovery;
  const marginHoldRef = useRef(false);
  marginHoldRef.current = Boolean(marginRecovery) || marginRecoveryState === 'UNREADABLE';
  const marginHold = marginHoldRef.current;
  const submittedMarginRef = useRef(null);
  // { requestId, life } = the margin editor lifetime whose explicit consent sent that original. Only
  // while that SAME margin editor is still shown may the original's result consume its preview/confirmation or
  // close it; a newer editor (TP/SL, another margin opening, other cycle) is never touched. Null = no owner
  // (restored after reload / adopted from another tab): results then only report and release the original.
  const marginOwnerRef = useRef(null);
  const marginEditorOwned = (requestId) => Boolean(marginOwnerRef.current) && marginOwnerRef.current.requestId === requestId
    && editorLifeRef.current.mode === 'MARGIN' && editorLifeRef.current.life === marginOwnerRef.current.life;
  const marginSealingRef = useRef(false);
  // read-only "check again" of an UNCONFIRMED original (one GET of the same UUID; never a resend).
  const [marginChecking, setMarginChecking] = useState(false);
  const marginCheckingRef = useRef(false);
  const [marginPollKey, setMarginPollKey] = useState(0);
  const currentProtection = positionProtectionSnapshot(position);
  const displayedProtection = positionProtectionSnapshot(quote?.current
    ? { ...position, ...quote.current }
    : position);
  // in the TP/SL section, retained (unconfirmed) native values are not shown as current.
  // The margin dialog keeps using displayedProtection unchanged.
  const shownProtection = protectionReason ? positionProtectionSnapshot({}) : displayedProtection;
  const unconfirmedNote = protectionReason ? 'Not confirmed by the exchange' : '';
  const estimatedMarginLiquidation = positionProtectionSnapshot({
    liquidationPrice: quote?.estimated?.liquidationPrice,
  }).liquidationPrice;
  const marginQuoteExchange = quote?.exchange === 'BINANCE' ? 'Binance' : 'Bybit';
  // Demo margin; Live: legacy number input and 1-argument validation: the Demo amount is a
  // text field, so its plain decimal syntax is validated explicitly (no hex/binary/Infinity/grouping).
  const marginDecimalText = protectionGuardRef.current.demo;
  const marginAmountError = mode === 'MARGIN'
    ? (marginDecimalText ? gridMarginAmountError(amount, { decimalSyntax: true }) : gridMarginAmountError(amount)) : '';
  const protectionChange = gridProtectionChangeSet({
    currentTakeProfit: currentProtection.takeProfit,
    currentStopLoss: currentProtection.stopLoss,
    takeProfit: tp,
    stopLoss: sl,
  });
  const marginFollowup = useRef(null);
  useEffect(() => { marginFollowup.current = null; }, [accountId, symbol]);
  const toggleMode = (nextMode, options = {}) => {
    marginFollowup.current = nextMode === 'MARGIN' ? options.onDone || null : null;
    if (nextMode === 'MARGIN' && options.amountUsdt != null) setAmount(String(options.amountUsdt));
    touchProtectionDraft(); // an older editor's request cannot restore a preview
    restartProtectionReseed(); // a new editor lifetime seeds itself from current values
    if (mode === nextMode) {
      setMode('');
      setQuote(null);
      setError('');
      return;
    }
    setMode(nextMode);
    setQuote(null);
    setError('');
    if (nextMode === 'PROTECTION') {
      // unconfirmed retained values are not seeded as editable current levels.
      if (protectionGuardRef.current.reason) {
        setTp('');
        setSl('');
      } else {
        setTp(currentProtection.takeProfit);
        setSl(currentProtection.stopLoss);
      }
    }
  };
  // one-shot controlled request (Demo KEEP confirmation) to open this existing editor.
  // Acted on once per request id; reports CLOSED / APPLIED / SUPERSEDED / UNMOUNTED back to the owner.
  // Without a request nothing here runs, so other callers keep their Cancel/apply behaviour.
  const protectionRequestRef = useRef(null);
  const protectionRequestId = protectionRequest?.id ?? null;
  useEffect(() => {
    const step = gridProtectionRequestStart(protectionRequestRef.current, protectionRequest, disabled || applying);
    protectionRequestRef.current = step.active;
    if (step.finish) { protectionRequest.onFinish(step.finish); return; }
    if (!step.open) return;
    if (mode === 'PROTECTION') protectionRequestRef.current = gridProtectionRequestMode(step.active, mode).active;
    marginFollowup.current = null;
    touchProtectionDraft(); // KEEP handoff opens a new editor lifetime
    restartProtectionReseed();
    setMode('PROTECTION'); setQuote(null); setError('');
    const seed = protectionGuardRef.current.reason ? positionProtectionSnapshot({}) : currentProtection;
    setTp(seed.takeProfit); setSl(seed.stopLoss);
  }, [protectionRequestId]);
  useEffect(() => {
    const step = gridProtectionRequestMode(protectionRequestRef.current, mode);
    protectionRequestRef.current = step.active;
    if (step.finish) step.active.onFinish(step.finish);
  }, [mode]);
  useEffect(() => () => {
    const finish = gridProtectionRequestUnmount(protectionRequestRef.current);
    if (finish) protectionRequestRef.current.onFinish(finish);
  }, []);
  // on a new Demo availability context (account/coin/run/cycle/position state) the TP/SL
  // preview and its confirmation are dropped and the draft restarts from the fresh native values
  // (empty while unconfirmed). Margin and other modes are untouched. An already submitted command
  // keeps its own status polling; it is neither cancelled nor replayed here.
  const protectionEpochSeenRef = useRef(protectionEpoch);
  useEffect(() => {
    if (protectionEpochSeenRef.current === protectionEpoch) return;
    protectionEpochSeenRef.current = protectionEpoch;
    protectionReseedRef.current = null; // a restored-DONE seed never crosses a context change
    // Demo margin: an open margin confirmation closes; the quote is already stale by epoch (it is
    // not cleared here, so a submitted transfer keeps its in-progress view). The amount draft is kept;
    // nothing is quoted or sent automatically.
    if (mode === 'MARGIN' && protectionGuardRef.current.demo) { closeConfirmation(); return; }
    if (mode !== 'PROTECTION') return;
    closeConfirmation();
    if (applying) return;
    touchProtectionDraft();
    restartProtectionReseed();
    setQuote(null); setError('');
    const seed = protectionGuardRef.current.reason ? positionProtectionSnapshot({}) : currentProtection;
    setTp(seed.takeProfit); setSl(seed.stopLoss);
  }, [protectionEpoch]);
  // Demo margin only: a new margin epoch (e.g. native margin mode change with the same protection
  // context) closes an open margin confirmation. The quote is already stale by epoch and is not cleared (a
  // submitted transfer keeps its in-progress view); the amount draft is kept; nothing is quoted or sent.
  // TP/SL and the other modes are untouched. Live: the margin epoch never changes, so this never acts.
  const marginEpochSeenRef = useRef(marginEpoch);
  useEffect(() => {
    if (marginEpochSeenRef.current === marginEpoch) return;
    marginEpochSeenRef.current = marginEpoch;
    if (mode === 'MARGIN' && marginGuardRef.current.demo) closeConfirmation();
  }, [marginEpoch]);
  // restored-DONE editor seed: applied once, in the first effect pass after the awaited refresh
  // (so `currentProtection` is the refreshed native snapshot of this render). Only for the SAME still-open
  // account/run/coin/generation, only in the open TP/SL editor, never while the position is unconfirmed or
  // locked, never while a newer original/submission is pending. Fields edited explicitly since the refresh
  // started are kept. The preview/confirmation are invalidated; nothing is quoted or sent here.
  useEffect(() => {
    const pending = protectionReseedRef.current;
    if (!pending) return;
    protectionReseedRef.current = null;
    const guard = protectionGuardRef.current;
    if (mode !== 'PROTECTION' || !guard.demo || guard.reason || guard.blocked || guard.epoch !== pending.epoch
      || !protectionRequestMatchesContext(pending.op, protectionContextRef.current)
      || recoveryBlockRef.current || submittedProtectionRef.current || applyingRef.current || protectionSubmitRef.current) return;
    const edits = protectionFieldEditsRef.current;
    const seed = protectionSeedAfterProof(pending.op, currentProtection, {
      takeProfit: edits.takeProfit !== pending.base.takeProfit, stopLoss: edits.stopLoss !== pending.base.stopLoss,
    });
    if (!seed || !Object.keys(seed).length) return;
    if ('takeProfit' in seed) setTp(seed.takeProfit);
    if ('stopLoss' in seed) setSl(seed.stopLoss);
    touchProtectionDraft(); setQuote(null); closeConfirmation();
  });
  // restore the stored original of this account+coin after reload/reopen/account return.
  // Leaving the account only stops reading it here; the stored original is kept, never cleared.
  useEffect(() => {
    if (!demoProtection || !accountId) { setRecovery(null); setRecoveryState(''); return; }
    const stored = readProtectionRequest(accountId, symbol, protectionStorage);
    if (stored.state === 'PENDING') {
      if (submittedProtectionRef.current?.requestId === stored.op.requestId) return; // tracked by direct polling
      setRecovery(stored.op); setRecoveryState(stored.op.commandId != null ? 'CHECKING' : 'UNCERTAIN');
      return;
    }
    setRecovery(null); setRecoveryState(stored.state === 'UNREADABLE' ? 'UNREADABLE' : '');
  }, [demoProtection, accountId, symbol]);
  // Puts a stored original under read-only reconciliation (never resent). An original of another
  // account is left stored and is restored when that account is open again.
  const enterRecovery = (op, state) => {
    submittedProtectionRef.current = null;
    if (op.accountId !== protectionContextRef.current.accountId) return;
    recoveryRef.current = op; recoveryBlockRef.current = true;
    touchProtectionDraft(); setQuote(null); closeConfirmation();
    setRecovery(op); setRecoveryState(state);
  };
  // Releases ONLY this original after its own terminal proof. If the browser keeps the record, tracking
  // stays visible and blocked (CLEAR_FAILED) instead of being silently lost. Returns whether released.
  const releaseProtectionOriginal = (op) => {
    if (clearProtectionRequest(op, protectionStorage) || readProtectionStored(op, protectionStorage) === 'NO') return true;
    if (op.accountId === protectionContextRef.current.accountId) {
      // In-memory marker only (never stored): the result is already reported, so it is not re-read here;
      // after a reload the stored record is resolved read-only again.
      const blocked = { ...op, clearFailed: true };
      recoveryRef.current = blocked; recoveryBlockRef.current = true;
      setRecovery(blocked); setRecoveryState('CLEAR_FAILED');
    }
    return false;
  };
  const previousProtectionText = (op, outcome) => `Previous TP/SL change ${op.symbol} ${outcome}. The currently open Grid was not changed by this request.`;
  // Applies an exact-proof result of the stored original. Returns true when reading should stop.
  // The proof (step.op) is kept apart from the context shown now: success, draft reset and editor
  // changes happen only if the SAME account/run/cycle is still shown AFTER every awaited refresh.
  const settleRecovery = async (step) => {
    const original = recoveryRef.current;
    if (!original || original.requestId !== step.op.requestId) return true;
    if (step.kind === 'MISMATCH') { setRecoveryState('MISMATCH'); return true; }
    if (step.kind === 'WAIT') {
      if (original.commandId == null) {
        // Only the exact original learns its command number. If the browser refuses the write, the
        // stored identity still resolves it by requestId, so tracking is not lost.
        saveProtectionRequest(step.op, protectionStorage);
        recoveryRef.current = step.op; setRecovery(step.op);
      }
      setRecoveryState('CHECKING');
      return false;
    }
    if (step.kind === 'UNCONFIRMED') {
      // The original entered the exchange engine and its result is unknown: it may still apply. Never a
      // release, never a resend, also after its Grid run ended (a terminal run is not proof);
      // the server holds new TP/SL intents and new Demo entries for this coin on this account.
      if (original.commandId == null) {
        saveProtectionRequest(step.op, protectionStorage);
        recoveryRef.current = step.op; setRecovery(step.op);
      }
      recoveryBlockRef.current = true;
      setRecoveryState(step.runEnded ? 'UNCONFIRMED_ENDED' : 'UNCONFIRMED');
      return true;
    }
    const proof = step;
    if (releaseProtectionOriginal(proof.op)) {
      recoveryRef.current = null; recoveryBlockRef.current = false;
      setRecovery(null); setRecoveryState('');
    }
    const sameNow = () => protectionRequestMatchesContext(proof.op, protectionContextRef.current);
    if (proof.kind === 'SEALED') {
      onNotice({ severity: 'info', text: `${proof.op.symbol}: ${PROTECTION_REQUEST_SEALED}` });
    } else if (proof.kind === 'REFUSED') {
      // Durable exact-ID refusal: nothing was admitted; a new change needs a fresh confirmed quote.
      const reason = proof.message || PROTECTION_REQUEST_REFUSED;
      if (sameNow()) { touchProtectionDraft(); setQuote(null); closeConfirmation(); setError(reason); }
      else onNotice({ severity: 'info', text: `Previous TP/SL change ${proof.op.symbol} was not accepted by the server. ${reason}` });
    } else if (proof.kind === 'ERROR') {
      onNotice({ severity: 'error', text: sameNow() ? (proof.message || 'TP/SL change not applied.')
        : `Previous TP/SL change ${proof.op.symbol} not applied. ${proof.message}`.trim() });
    } else if (sameNow()) {
      // explicit TP/SL edits made during the awaited refresh are counted from here.
      const editBase = { ...protectionFieldEditsRef.current };
      protectionEditBaseRef.current = editBase;
      let base = editBase;
      try { await onDone(); } finally {
        base = protectionEditBaseRef.current || editBase; // rebased if an editor seed ran meanwhile
        protectionEditBaseRef.current = null;
      }
      // A new account/run/cycle may have arrived during the awaited refresh: re-check before success.
      if (sameNow()) {
        touchProtectionDraft(); setQuote(null); closeConfirmation();
        // the open editor is re-seeded from the refreshed confirmed levels and this exact proof
        // (never the pre-change open-time values), after the refreshed render; see the reseed effect.
        protectionReseedRef.current = { op: proof.op, epoch: protectionGuardRef.current.epoch, base };
        onNotice({ severity: 'success', text: `TP/SL ${proof.op.symbol} changed. Exchange data has been updated.` });
      } else {
        onNotice({ severity: 'info', text: previousProtectionText(proof.op, 'confirmed') });
      }
    } else {
      onNotice({ severity: 'info', text: previousProtectionText(proof.op, 'confirmed') });
    }
    return true;
  };
  // Read-only reconciliation is bound to the account the original belongs to.
  const recoveryReadable = (requestId) => recoveryRef.current?.requestId === requestId
    && recoveryRef.current.accountId === protectionContextRef.current.accountId && !recoveryRef.current.clearFailed;
  useEffect(() => {
    if (!recovery) return undefined;
    let active = true;
    let timer = null;
    const requestId = recovery.requestId;
    const poll = async () => {
      if (!active || !recoveryReadable(requestId)) return;
      try {
        const result = await api.getGridProtectionRequest(requestId);
        if (!active || !recoveryReadable(requestId)) return;
        const stop = await settleRecovery(protectionLookupStep(recoveryRef.current, result));
        if (!active || stop) return;
        timer = window.setTimeout(poll, 1500);
      } catch (requestError) {
        if (!active) return;
        // 404 is not proof that the change was not accepted (the original may still be in flight);
        // nothing is sent again.
        if (recoveryReadable(requestId)) setRecoveryState(protectionLookupFailure(requestError));
        timer = window.setTimeout(poll, 3000);
      }
    };
    timer = window.setTimeout(poll, 300);
    return () => { active = false; window.clearTimeout(timer); };
  }, [recovery?.requestId, api]);
  // Explicit user cancel of an unconfirmed SEND after "not found": the server returns the original if it
  // was accepted (an accepted change is not cancelled and its result is shown), otherwise reserves the
  // identity as not applied, so a late copy can never change the position. Never a new change.
  const sealOriginal = async () => {
    const original = recoveryRef.current;
    if (!original || sealingRef.current || !recoveryReadable(original.requestId)) return;
    sealingRef.current = true; setSealing(true);
    try {
      const result = await api.sealGridProtectionRequest(original.requestId,
        { symbol: original.symbol, ...original.changes }, protectionRequestIdentity(original));
      if (recoveryReadable(original.requestId)) await settleRecovery(protectionLookupStep(recoveryRef.current, result));
    } catch {
      // The original stays stored and blocked; the read-only check continues.
      if (recoveryRef.current?.requestId === original.requestId) {
        onNotice({ severity: 'warning', text: `${original.symbol}: the TP/SL change could not be cancelled. It was not sent again; checking continues.` });
      }
    } finally { sealingRef.current = false; setSealing(false); }
  };
  // restore the stored margin original of this account+coin after reload/reopen/account return.
  // Leaving the account/run only stops reading it here; the stored original is kept, never cleared.
  useEffect(() => {
    if (!demoProtection || !accountId) { setMarginRecovery(null); setMarginRecoveryState(''); return; }
    const stored = readMarginRequest(accountId, symbol, protectionStorage);
    if (stored.state === 'PENDING') {
      if (submittedMarginRef.current?.requestId === stored.op.requestId) return; // tracked by direct polling
      setMarginRecovery(stored.op); setMarginRecoveryState(stored.op.commandId != null ? 'CHECKING' : 'UNCERTAIN');
      return;
    }
    setMarginRecovery(null); setMarginRecoveryState(stored.state === 'UNREADABLE' ? 'UNREADABLE' : '');
  }, [demoProtection, accountId, symbol]);
  // Puts a stored margin original under read-only reconciliation (never resent). An original of another account
  // stays stored and is restored when that account is open again. The reviewed quote/consent is consumed, but
  // ONLY in the margin editor that sent it (`ownerLife`) and only while that editor is still the one shown: a
  // TP/SL editor or a newer editor opened while the POST was in flight keeps its own draft/quote/confirmation.
  const enterMarginRecovery = (op, state, ownerLife = null) => {
    submittedMarginRef.current = null;
    if (op.accountId !== protectionContextRef.current.accountId) return;
    if (ownerLife != null) marginOwnerRef.current = { requestId: op.requestId, life: ownerLife };
    else if (marginOwnerRef.current?.requestId !== op.requestId) marginOwnerRef.current = null;
    marginRecoveryRef.current = op; marginHoldRef.current = true;
    if (marginEditorOwned(op.requestId)) { touchProtectionDraft(); setQuote(null); closeConfirmation(); }
    setMarginRecovery(op); setMarginRecoveryState(state);
  };
  // Releases ONLY this original after its own terminal proof; a failed browser clear stays visible and blocked.
  const releaseMarginOriginal = (op) => {
    if (clearMarginRequest(op, protectionStorage) || readMarginStored(op, protectionStorage) === 'NO') return true;
    if (op.accountId === protectionContextRef.current.accountId) {
      const blocked = { ...op, clearFailed: true }; // in-memory marker only, never stored
      marginRecoveryRef.current = blocked; marginHoldRef.current = true;
      setMarginRecovery(blocked); setMarginRecoveryState('CLEAR_FAILED');
    }
    return false;
  };
  const previousMarginText = (op, outcome) => `Previous ${op.symbol} margin top-up of ${op.amountUsdt} USDT: ${outcome}. The Grid open now was not changed by this request.`;
  // Applies an exact-proof result of the stored margin original. Returns true when reading should stop. Every
  // proved terminal result consumes the reviewed quote: another top-up needs a new quote and explicit consent.
  const settleMarginRecovery = async (step) => {
    const original = marginRecoveryRef.current;
    if (!original || original.requestId !== step.op?.requestId) return true;
    if (step.kind === 'MISMATCH') { setMarginRecoveryState('MISMATCH'); return true; }
    if (step.kind === 'WAIT' || step.kind === 'ACCEPTED' || step.kind === 'UNCONFIRMED') {
      if (original.commandId == null) {
        // Only the exact original learns its command number; a refused write still resolves by requestId.
        saveMarginRequest(step.op, protectionStorage);
        marginRecoveryRef.current = step.op; setMarginRecovery(step.op);
      }
      // UNCONFIRMED: the transfer may have reached the exchange. Never a release or resend; the server's
      // existing account operation lock also holds new top-ups until reconciliation.
      setMarginRecoveryState(step.kind === 'WAIT' ? 'CHECKING' : step.kind);
      return step.kind === 'UNCONFIRMED';
    }
    const proof = step;
    if (releaseMarginOriginal(proof.op)) {
      marginRecoveryRef.current = null; marginHoldRef.current = false;
      setMarginRecovery(null); setMarginRecoveryState('');
    }
    const sameNow = () => marginRequestMatchesContext(proof.op, protectionContextRef.current);
    // re-checked against the LATEST editor at each step (also after the awaited refresh): only the
    // margin editor that sent this original is consumed/closed; any other or newer editor is left as it is.
    const consumeOwnedEditor = () => {
      if (!marginEditorOwned(proof.op.requestId)) return false;
      touchProtectionDraft(); setQuote(null); closeConfirmation();
      return true;
    };
    try {
      if (proof.kind === 'SEALED') {
        consumeOwnedEditor();
        onNotice({ severity: 'info', text: `${proof.op.symbol}: ${MARGIN_REQUEST_SEALED}` });
      } else if (proof.kind === 'REFUSED' || proof.kind === 'NOT_SENT' || proof.kind === 'REJECTED') {
        const base = proof.kind === 'REFUSED' ? MARGIN_REQUEST_REFUSED : proof.kind === 'REJECTED' ? MARGIN_REQUEST_REJECTED : MARGIN_REQUEST_NOT_SENT;
        const reason = proof.message ? `${base} ${proof.message}` : base;
        if (!sameNow()) onNotice({ severity: 'info', text: `${previousMarginText(proof.op, 'not completed')} ${reason}` });
        else if (consumeOwnedEditor()) setError(reason);
        else onNotice({ severity: 'warning', text: `${proof.op.symbol}: ${reason}` });
      } else if (sameNow()) {
        await onDone();
        if (sameNow()) {
          // Normal completion of the margin editor that sent it (unchanged UX): consumed preview, editor closed and
          // its follow-up run. Never closes a TP/SL or newer editor shown meanwhile.
          if (consumeOwnedEditor()) {
            setMode('');
            const afterMargin = marginFollowup.current;
            marginFollowup.current = null;
            void afterMargin?.();
          }
          onNotice({ severity: 'success', text: `${proof.op.symbol} margin changed. Exchange data has been updated.` });
        } else {
          onNotice({ severity: 'info', text: previousMarginText(proof.op, 'confirmed') });
        }
      } else {
        onNotice({ severity: 'info', text: previousMarginText(proof.op, 'confirmed') });
      }
    } finally {
      if (marginOwnerRef.current?.requestId === proof.op.requestId) marginOwnerRef.current = null;
    }
    return true;
  };
  // Read-only reconciliation is bound to the account the original belongs to.
  const marginRecoveryReadable = (requestId) => marginRecoveryRef.current?.requestId === requestId
    && marginRecoveryRef.current.accountId === protectionContextRef.current.accountId && !marginRecoveryRef.current.clearFailed;
  useEffect(() => {
    if (!marginRecovery) return undefined;
    let active = true;
    let timer = null;
    const requestId = marginRecovery.requestId;
    const poll = async () => {
      if (!active || !marginRecoveryReadable(requestId)) return;
      try {
        const result = await api.getGridMarginRequest(requestId);
        if (!active || !marginRecoveryReadable(requestId)) return;
        const stop = await settleMarginRecovery(marginLookupStep(marginRecoveryRef.current, result));
        if (!active || stop) return;
        timer = window.setTimeout(poll, 1500);
      } catch (requestError) {
        if (!active) return;
        // 404 is not proof that the top-up was not accepted (it may still be in flight); nothing is sent again.
        if (marginRecoveryReadable(requestId)) setMarginRecoveryState(marginLookupFailure(requestError));
        timer = window.setTimeout(poll, 3000);
      }
    };
    timer = window.setTimeout(poll, 300);
    return () => { active = false; window.clearTimeout(timer); };
  }, [marginRecovery?.requestId, marginPollKey, api]);
  // UNCONFIRMED stops the automatic reading (the transfer may have reached the exchange). The shared read-only
  // "check again" reads the SAME original once by its UUID: a later exact proof (e.g. DONE with the native ACK)
  // releases it without a reload; nothing is ever sent again. A proof for another/older original or another
  // account is ignored (settle/marginRecoveryReadable bind it to the current original).
  const checkMarginOriginal = async () => {
    const original = marginRecoveryRef.current;
    if (!original || marginCheckingRef.current || marginSealingRef.current || !marginRecoveryReadable(original.requestId)) return;
    marginCheckingRef.current = true; setMarginChecking(true);
    try {
      const result = await api.getGridMarginRequest(original.requestId);
      if (!marginRecoveryReadable(original.requestId)) return;
      const stop = await settleMarginRecovery(marginLookupStep(marginRecoveryRef.current, result));
      // Back to an in-progress state: resume the automatic read-only polling of the same original.
      if (!stop && marginRecoveryRef.current?.requestId === original.requestId) setMarginPollKey((key) => key + 1);
    } catch {
      // Not proof of anything (incl. 404): the original stays held; nothing is sent again.
      if (marginRecoveryRef.current?.requestId === original.requestId) {
        onNotice({ severity: 'warning', text: `${original.symbol}: ${MARGIN_REQUEST_LOOKUP_FAILED}` });
      }
    } finally { marginCheckingRef.current = false; setMarginChecking(false); }
  };
  // Explicit user cancel after "not found": the server returns the original if it was admitted (it is not
  // cancelled and no native action is taken), otherwise reserves the identity as never executable.
  const sealMarginOriginal = async () => {
    const original = marginRecoveryRef.current;
    if (!original || marginSealingRef.current || marginCheckingRef.current || !marginRecoveryReadable(original.requestId)) return;
    marginSealingRef.current = true; setMarginSealing(true);
    try {
      const result = await api.sealGridMarginRequest(original.requestId, marginRequestPayload(original), marginRequestIdentity(original));
      if (marginRecoveryReadable(original.requestId)) await settleMarginRecovery(marginLookupStep(marginRecoveryRef.current, result));
    } catch {
      if (marginRecoveryRef.current?.requestId === original.requestId) {
        onNotice({ severity: 'warning', text: `${original.symbol}: the margin top-up could not be cancelled. It was not sent again; checking continues.` });
      }
    } finally { marginSealingRef.current = false; setMarginSealing(false); }
  };
  useEffect(() => {
    if (mode !== 'PROTECTION' || !positionOnly || disabled || protectionReason) {
      setTpSuggestion(null);
      setTpSuggestionError('');
      setTpSuggestionLoading(false);
      return undefined;
    }
    let active = true;
    setTpSuggestion(null);
    setTpSuggestionError('');
    setTpSuggestionLoading(true);
    api.quoteGridPositionControl({ symbol, action: 'PROTECTION_SUGGESTION' })
      .then((result) => { if (active) setTpSuggestion(result); })
      .catch((requestError) => { if (active) setTpSuggestionError(requestError.message); })
      .finally(() => { if (active) setTpSuggestionLoading(false); });
    return () => { active = false; };
  }, [api, symbol, mode, positionOnly, disabled, protectionReason, protectionEpoch]);
  const calculate = async () => {
    // Demo, TP/SL and margin: a Check captured by an older render/draft, or fired while a
    // submitted command is pending, does nothing (it would quote outdated values or alter the pending
    // target's view).
    const quoteDemo = (mode === 'PROTECTION' || mode === 'MARGIN') && protectionGuardRef.current.demo;
    if (quoteDemo && (protectionDraftRevision !== protectionDraftRevRef.current
      || applyingRef.current || protectionSubmitRef.current)) return;
    // no new TP/SL quote while an earlier original change is unresolved.
    if (mode === 'PROTECTION' && protectionGuardRef.current.demo && recoveryBlockRef.current) return;
    // no new margin quote while an earlier original top-up of this coin is unresolved.
    if (mode === 'MARGIN' && protectionGuardRef.current.demo && (marginHoldRef.current || submittedMarginRef.current)) return;
    // Demo margin: no quote request while the LATEST margin availability refuses (position not
    // confirmed OPEN, operation lock, unmounted editor); the window-level reason already explains it.
    if (mode === 'MARGIN' && marginRefused()) { closeConfirmation(); return; }
    // This Check supersedes every earlier one; its own result is bound to this draft and request.
    const requestSeq = quoteDemo ? ++protectionRequestSeqRef.current : null;
    const draftRevision = quoteDemo ? protectionDraftRevRef.current : null;
    if (quoteDemo) { protectionAcceptedRef.current = null; closeConfirmation(); }
    setError(''); setQuote(null);
    if (mode === 'MARGIN' && marginAmountError) {
      setError(marginAmountError);
      return;
    }
    // defence (not only the disabled button): no quote request without a confirmed OPEN position.
    const guard = protectionGuardRef.current;
    const marginGuard = marginGuardRef.current; // margin epoch of this Calculate
    if (mode === 'PROTECTION' && guard.reason) {
      closeConfirmation();
      setError(guard.reason);
      return;
    }
    // Demo operation lock (button already disabled; the existing lock notice explains it).
    if (mode === 'PROTECTION' && guard.blocked) {
      closeConfirmation();
      return;
    }
    if (mode === 'PROTECTION' && protectionChange.error) {
      setError(protectionChange.error);
      return;
    }
    // A result that resolves after the availability context changed (even if it recovered) is ignored.
    // Demo: so is a result (success or error) of an older draft revision or an older Check.
    const superseded = () => quoteDemo && (protectionRequestSeqRef.current !== requestSeq
      || protectionDraftRevRef.current !== draftRevision);
    // Demo margin: likewise a result (success or error) after the availability context changed
    // (even if it recovered, ABA) or while the latest margin availability refuses.
    // also after a margin epoch change (native margin mode, incl. Isolated → Cross → Isolated).
    const marginOutdated = () => mode === 'MARGIN' && quoteDemo && (protectionGuardRef.current.epoch !== guard.epoch
      || marginGuardRef.current.epoch !== marginGuard.epoch || marginRefused());
    const outdated = () => (mode === 'PROTECTION' && protectionGuardRef.current.epoch !== guard.epoch) || marginOutdated() || superseded();
    try {
      const result = await api.quoteGridPositionControl({ symbol, action: mode, amountUsdt: mode === 'MARGIN' ? Number(amount) : null, ...(mode === 'PROTECTION' ? protectionChange.changes : {}) });
      if (outdated()) return;
      if (mode === 'PROTECTION') protectionQuoteEpochRef.current = guard.epoch;
      // `epoch` and `marginEpoch` are UI bookkeeping only; gridProtectionQuoteAdmitted
      // ignores them (only marginQuoteAdmitted reads them), nothing is sent.
      if (quoteDemo) protectionAcceptedRef.current = { quote: result, draftRevision, requestSeq, epoch: guard.epoch, marginEpoch: marginGuard.epoch };
      setQuote(result);
    }
    catch (requestError) { if (!outdated()) setError(requestError.message); }
  };
  const protectionQuoteStale = mode === 'PROTECTION' && Boolean(quote)
    && (Boolean(protectionReason) || protectionQuoteEpochRef.current !== protectionEpoch || !protectionQuoteAdmitted(quote));
  // Demo margin: a margin quote is shown/confirmable only as the accepted quote of the current
  // draft and latest request. Live: always false (legacy). Margin availability rules are not changed here.
  // Demo margin: also stale under the latest margin unavailability or after an epoch change.
  const marginQuoteStale = mode === 'MARGIN' && Boolean(quote) && !marginQuoteAdmitted(quote);
  const apply = async () => {
    if (!quote || disabled) return;
    let protectionSubmit = false; // Demo submission tracked by the lifecycle (TP/SL or margin)
    if (mode === 'MARGIN' && protectionGuardRef.current.demo) {
      // Demo margin: same admission as TP/SL; a callback closing over an older margin quote
      // is refused even after a fresh quote became valid; a pending submission is never replayed.
      // and the latest margin availability/epoch admission, checked before any action.
      if (!marginQuoteAdmitted(quote) || applyingRef.current || protectionSubmitRef.current) {
        closeConfirmation();
        return;
      }
      protectionSubmit = true;
    }
    if (mode === 'PROTECTION') {
      const guard = protectionGuardRef.current;
      if (guard.reason || guard.blocked || protectionQuoteEpochRef.current !== guard.epoch) {
        closeConfirmation(); setQuote(null);
        setError(guard.reason || '');
        return;
      }
      // Demo: only the quote accepted for the current draft and latest Check; a callback
      // closing over an older quote is refused even after a fresh quote became valid. The current
      // preview is left as is. A pending submission is never replayed.
      if (guard.demo && (!protectionQuoteAdmitted(quote) || applyingRef.current || protectionSubmitRef.current)) {
        closeConfirmation();
        return;
      }
      protectionSubmit = guard.demo;
    }
    // Demo TP/SL: the exact reviewed intent and pinned context are stored BEFORE the POST.
    // Unavailable storage or context => explicit block, nothing is sent. One unresolved original per coin.
    let original = null;
    if (mode === 'PROTECTION' && protectionGuardRef.current.demo) {
      const stored = readProtectionRequest(accountId, symbol, protectionStorage);
      if (recoveryBlockRef.current || submittedProtectionRef.current || stored.state !== 'NONE') {
        closeConfirmation();
        setError(stored.state === 'UNAVAILABLE' ? PROTECTION_REQUEST_STORAGE_BLOCKED : PROTECTION_REQUEST_BUSY);
        return;
      }
      let requestId = '';
      try { requestId = window.crypto.randomUUID(); } catch { requestId = ''; }
      original = requestId ? prepareProtectionRequest(
        { accountId, symbol, runId: row?.run_id, cycleGeneration: row?.cycle_generation, quote }, requestId) : null;
      if (!original || !saveProtectionRequest(original, protectionStorage)) {
        closeConfirmation();
        setError(requestId && !original ? PROTECTION_REQUEST_CONTEXT_BLOCKED : PROTECTION_REQUEST_STORAGE_BLOCKED);
        return;
      }
      submittedProtectionRef.current = original;
    }
    // Demo margin: the exact reviewed top-up (quote amount text) and pinned account/run/coin/cycle are
    // stored and read back BEFORE the POST. Unavailable/unreadable storage, missing context or an unresolved
    // original of this coin => explicit block, nothing is sent. All synchronous: a second callback/Enter/double
    // click before the POST returns finds the occupied slot and the submit flag and sends nothing.
    let marginOriginal = null;
    // the margin editor lifetime giving this consent (owner of the original's later result).
    const marginOwnerLife = editorLifeRef.current.mode === 'MARGIN' ? editorLifeRef.current.life : null;
    if (mode === 'MARGIN' && protectionGuardRef.current.demo) {
      const stored = readMarginRequest(accountId, symbol, protectionStorage);
      if (marginHoldRef.current || submittedMarginRef.current || stored.state !== 'NONE') {
        closeConfirmation();
        setError(stored.state === 'UNAVAILABLE' ? MARGIN_REQUEST_STORAGE_BLOCKED
          : stored.state === 'UNREADABLE' ? MARGIN_REQUEST_UNREADABLE : MARGIN_REQUEST_BUSY);
        // An original written meanwhile (e.g. by another tab) is adopted read-only, never resent. This editor's
        // own preview is consumed now (synchronously, it is the one shown); the adopted original has no owner here.
        if (stored.state === 'PENDING' && !marginHoldRef.current && !submittedMarginRef.current) {
          touchProtectionDraft(); setQuote(null);
          enterMarginRecovery(stored.op, 'UNCERTAIN');
        }
        return;
      }
      let requestId = '';
      try { requestId = window.crypto.randomUUID(); } catch { requestId = ''; }
      marginOriginal = requestId ? prepareMarginRequest(
        { accountId, symbol, runId: row?.run_id, cycleGeneration: row?.cycle_generation, quote }, requestId) : null;
      if (!marginOriginal || !saveMarginRequest(marginOriginal, protectionStorage)) {
        closeConfirmation();
        setError(requestId && !marginOriginal ? MARGIN_REQUEST_CONTEXT_BLOCKED : MARGIN_REQUEST_STORAGE_BLOCKED);
        return;
      }
      submittedMarginRef.current = marginOriginal;
    }
    if (protectionSubmit) protectionSubmitRef.current = true;
    setError('');
    try {
      const result = mode === 'MARGIN'
        ? await operations.withMarginPending(accountId, symbol, () => (marginOriginal
          // Demo: exact quote amount text in the body plus the identity; Live: legacy Number body unchanged.
          ? api.addGridMargin({ symbol, amountUsdt: quote.amountUsdt }, marginRequestIdentity(marginOriginal))
          : api.addGridMargin({ symbol, amountUsdt: Number(quote.amountUsdt) })))
        : original
          ? await api.updateGridProtection({ symbol, ...quote.changes }, protectionRequestIdentity(original))
          : await api.updateGridProtection({ symbol, ...quote.changes });
      if (original) {
        // The response must prove THIS original (identity, account, run, coin, generation, changed and
        // reviewed values) and a fresh admission. Anything else — missing/wrong metadata or a replayed
        // terminal result — is resolved read-only through the same identity; never claimed here.
        const step = protectionLookupStep(original, result);
        if (step.kind !== 'WAIT') { enterRecovery(original, 'UNCERTAIN'); return; }
        const accepted = step.op;
        saveProtectionRequest(accepted, protectionStorage); // only the exact same intent may learn it
        if (accepted.accountId !== protectionContextRef.current.accountId) {
          // Another account is shown now: no polling under it. The stored original is restored and
          // resolved read-only when its account is open again.
          submittedProtectionRef.current = null;
          onNotice({ severity: 'info', text: `TP/SL change ${accepted.symbol} accepted. The result will be shown on its account; it is not sent again.` });
          return;
        }
        if (!protectionRequestMatchesContext(accepted, protectionContextRef.current)) {
          enterRecovery(accepted, 'CHECKING'); // a new run/cycle is shown: never success for it
          return;
        }
        submittedProtectionRef.current = accepted;
      }
      if (marginOriginal) {
        // the answer must prove THIS original (identity, account, run, coin, generation, exact amount)
        // and a fresh admission; anything else (missing/wrong metadata, a replayed terminal result) is resolved
        // read-only through the same identity and never claimed here.
        const step = marginLookupStep(marginOriginal, result);
        if (step.kind !== 'WAIT' && step.kind !== 'ACCEPTED') { enterMarginRecovery(marginOriginal, 'UNCERTAIN', marginOwnerLife); return; }
        const accepted = step.op;
        saveMarginRequest(accepted, protectionStorage); // durable metadata: the exact original learns its command number
        if (accepted.accountId !== protectionContextRef.current.accountId) {
          submittedMarginRef.current = null; // resolved read-only when its account is open again
          onNotice({ severity: 'info', text: `The margin top-up for ${accepted.symbol} was accepted. The result will be shown on its account; it is not sent again.` });
          return;
        }
        // The validated echo proves admission only. The financial result (and every release) is decided ONLY by
        // the read-only lookup of the SAME UUID: DONE with the native ACK, or a proved NOT_SENT / REJECTED /
        // REFUSED / SEALED. The generic command status (DONE/ERROR/missing) is never consulted for it and never
        // releases the original; no new quote and no new POST until that proof. Same controller as after a lost
        // answer or a reload (also when another run/cycle is shown now: never a success claim for it).
        enterMarginRecovery(accepted, step.kind === 'ACCEPTED' ? 'ACCEPTED' : 'CHECKING', marginOwnerLife);
        return;
      }
      if (protectionSubmit) applyingRef.current = true;
      setCommandId(result.commandId);
      onNotice({ severity: 'info', text: mode === 'MARGIN' ? `Adding margin to ${symbol}…` : `Applying new TP/SL for ${symbol}...` });
    } catch (requestError) {
      if (original) {
        // No received status (401/403/404/409/422/5xx) or transport error is proof of refusal: the
        // original may have been accepted. Keep it, resolve it read-only (exact-ID durable refusal,
        // the accepted original, or an explicit user seal), never resend it.
        enterRecovery(original, 'UNCERTAIN');
        return;
      }
      if (marginOriginal) {
        // no received status (incl. 404/409/422) or transport error/timeout proves that the top-up was
        // not admitted or not sent. Keep the original, resolve it read-only, never resend it.
        enterMarginRecovery(marginOriginal, 'UNCERTAIN', marginOwnerLife);
        return;
      }
      setError(requestError.message);
    }
    finally { if (protectionSubmit) protectionSubmitRef.current = false; }
  };
  useEffect(() => {
    if (commandId == null) return undefined;
    let active = true;
    let timer = null;
    const completedMode = mode;
    // Demo TP/SL: the stored original of this command; cleared only on its own result.
    const original = submittedProtectionRef.current?.commandId === commandId ? submittedProtectionRef.current : null;
    const releaseOriginal = () => {
      if (!original) return;
      if (submittedProtectionRef.current?.requestId === original.requestId) submittedProtectionRef.current = null;
      releaseProtectionOriginal(original); // a failed clear stays visible and blocked (CLEAR_FAILED)
    };
    // a Demo margin original never reaches this generic command polling (its result is decided only by
    // the exact UUID lookup, see apply/settleMarginRecovery). Here: Live/legacy margin and TP/SL, unchanged.
    const poll = async () => {
      try {
        const command = await api.getMultiGridCommand(commandId);
        if (!active) return;
        if (command.status === 'ERROR' && original) {
          // a Demo ERROR is not by itself proof that nothing reached the exchange. The original
          // is resolved read-only by its exact identity: proved NOT_SENT releases it, UNCONFIRMED keeps it.
          setError(''); setCommandId(null);
          enterRecovery(original, 'CHECKING');
          return;
        }
        if (command.status === 'ERROR') {
          releaseOriginal();
          const message = command.error || 'Bybit did not apply the position change.';
          setError(''); setCommandId(null);
          onNotice({ severity: 'error', text: message });
          return;
        }
        if (command.status === 'DONE') {
          releaseOriginal();
          if (original && !protectionRequestMatchesContext(original, protectionContextRef.current)) {
            // Another account/run/cycle is shown now: no success claim for it and no draft overwrite.
            setCommandId(null);
            onNotice({ severity: 'info', text: previousProtectionText(original, 'confirmed') });
            return;
          }
          await onDone();
          if (!active) return;
          if (original && !protectionRequestMatchesContext(original, protectionContextRef.current)) {
            // the context changed during the awaited refresh — no success claim, no draft reset.
            setCommandId(null);
            onNotice({ severity: 'info', text: previousProtectionText(original, 'confirmed') });
            return;
          }
          if (completedMode === 'PROTECTION') protectionRequestRef.current = gridProtectionRequestApplied(protectionRequestRef.current);
          // the executed quote is consumed; a captured Save/Confirm cannot submit it again.
          touchProtectionDraft();
          setCommandId(null); setQuote(null); setMode('');
          const afterMargin = marginFollowup.current;
          marginFollowup.current = null;
          if (completedMode === 'MARGIN') void afterMargin?.();
          onNotice({
            severity: 'success',
            text: completedMode === 'MARGIN'
              ? `${symbol} margin changed. Exchange data has been updated.`
              : `TP/SL ${symbol} changed. Exchange data has been updated.`,
          });
          return;
        }
        timer = window.setTimeout(poll, 800);
      } catch (requestError) {
        if (!active) return;
        onNotice({ severity: 'warning', text: `The change is in progress, but the status check is temporarily unavailable: ${requestError.message}` });
        timer = window.setTimeout(poll, 2000);
      }
    };
    timer = window.setTimeout(poll, 400);
    return () => { active = false; window.clearTimeout(timer); };
  }, [commandId, mode, onDone, onNotice, symbol]);
  const closeSettings = () => {
    marginFollowup.current = null; touchProtectionDraft();
    if (protectionGuardRef.current.demo) closeConfirmation(); // closing the parent revokes consent
    setMode('');
  };
  // explicit TP/SL draft edits (typing, clear-SL, suggested TP) invalidate the preview, the
  // open confirmation (Demo) and every in-flight Check at once. Demo: refused while a command is pending.
  // Demo: a submission/command of either quote mode is pending (Live: never).
  const quoteSubmitPending = () => protectionGuardRef.current.demo && (applyingRef.current || protectionSubmitRef.current);
  const protectionDraftRefused = () => protectionLocked() || quoteSubmitPending()
    || (protectionGuardRef.current.demo && recoveryBlockRef.current); // unresolved original
  const editProtectionDraft = (change, field) => {
    if (protectionDraftRefused()) return;
    // an accepted explicit edit of this field is kept by a later restored-DONE seed.
    if (field === 'takeProfit' || field === 'stopLoss') protectionFieldEditsRef.current[field] += 1;
    change();
    touchProtectionDraft();
    setQuote(null); setError('');
    if (protectionGuardRef.current.demo) closeConfirmation();
  };
  const controlsDisabled = disabled || applying;
  // TP/SL lock. Margin keeps controlsDisabled; the other protection-window settings use
  // protectionSettingsReadOnly (Demo) in addition to their existing locks.
  const protectionControlsDisabled = controlsDisabled || Boolean(protectionReason) || protectionGuardRef.current.blocked
    || recoveryBlocked; // (Demo only; always false on Live)
  const resetPreview = () => { setQuote(null); setError(''); };
  // Demo margin: an explicit amount edit invalidates the preview, the open confirmation and
  // every in-flight margin quote at once; refused while a submission/command is pending. Margin
  // disabled/numeric validation is unchanged (controlsDisabled, gridMarginAmountError). Live: legacy.
  // Demo margin: an accepted edit (typed or pasted) is stored canonically — a single decimal
  // comma becomes a dot (gridDecimalInput); ambiguous spellings are kept as typed and blocked by validation.
  const editMarginAmount = (value) => {
    if (!protectionGuardRef.current.demo) { setAmount(value); resetPreview(); return; }
    if (quoteSubmitPending() || marginRefused()) return; // latest margin availability
    if (marginHoldRef.current || submittedMarginRef.current) return; // unresolved original top-up
    setAmount(gridDecimalInput(value));
    touchProtectionDraft();
    resetPreview();
    closeConfirmation();
  };
  // (Demo margin; Live: marginReason is always '', i.e. controlsDisabled unchanged).
  // Demo: an unresolved original top-up of this coin keeps the add-margin controls read-only
  // (marginHold is always false on Live).
  const marginControlsDisabled = controlsDisabled || Boolean(marginReason) || marginHold;
  const submitButtons = <>
    <Button variant="outlined" disabled={(mode === 'PROTECTION' ? protectionControlsDisabled : marginControlsDisabled) || Boolean(marginAmountError)} onClick={calculate}>{mode === 'PROTECTION' ? 'Check TP/SL' : 'Calculate'}</Button>
    {quote ? <Button variant="contained" disabled={controlsDisabled || (mode === 'PROTECTION' && (protectionQuoteStale || recoveryBlocked)) || marginQuoteStale || (mode === 'MARGIN' && marginHold)}
      startIcon={applying ? <CircularProgress size={16} color="inherit" /> : null}
      onClick={() => {
        if (mode === 'PROTECTION' && (protectionLocked() || protectionQuoteEpochRef.current !== protectionGuardRef.current.epoch)) return;
        if (mode === 'PROTECTION' && protectionGuardRef.current.demo && recoveryBlockRef.current) return; //
        if (mode === 'MARGIN' && protectionGuardRef.current.demo && (marginHoldRef.current || submittedMarginRef.current)) return; //
        // Demo, both modes: only the accepted quote of the current draft/latest request, and
        // not while a submission is pending. Live: always admitted (legacy).
        if (!protectionQuoteAdmitted(quote) || quoteSubmitPending()) return;
        if (mode === 'MARGIN' && !marginQuoteAdmitted(quote)) return; // (Demo; Live: admitted)
        // Demo: an explicit open starts a new confirmation session (a duplicate open of the same
        // still-open session keeps it). Live: legacy boolean.
        setConfirmApply(protectionGuardRef.current.demo ? confirmSessionsRef.current.open(confirmationContext()) : true);
      }}>{applying ? 'Applying…' : mode === 'PROTECTION' ? 'Save TP/SL' : 'Confirm'}</Button> : null}
  </>;
  const errorNotice = error ? <EventNotice severity="error" noticeKey={accountId} onClose={() => setError('')}>{error}</EventNotice> : null;
  // status of an unresolved original TP/SL change (Demo only). The in-editor alert stays while
  // it is unresolved; hiding the floating notice does not unblock anything.
  const recoveryText = recoveryState ? PROTECTION_RECOVERY_TEXT[recoveryState] || '' : '';
  const recoverySent = recovery?.changes ? [
    recovery.changes.takeProfit != null ? `TP → ${recovery.changes.takeProfit}` : '',
    recovery.changes.stopLoss != null ? `SL → ${Number(recovery.changes.stopLoss) === 0 ? 'remove' : recovery.changes.stopLoss}` : '',
  ].filter(Boolean).join('; ') : '';
  const recoveryKey = `${recovery?.requestId || ''}:${recoveryState}`;
  const recoveryNotice = recoveryText && recoveryNoticeHidden !== recoveryKey
    ? <EventNotice severity="warning" noticeKey={`protection-request:${accountId}:${symbol}`} onClose={() => setRecoveryNoticeHidden(recoveryKey)}>{`${symbol}: ${recoveryText}`}</EventNotice>
    : null;
  // status of an unresolved original margin top-up (Demo only), shown with the shared recovery alert in
  // the margin window; the floating notice can be hidden without unblocking anything. The notice uses the same
  // severity as the alert: a normal wait (CHECKING/ACCEPTED) is info; uncertainty is warning; contradiction is error.
  const marginRecoveryShown = marginRecoveryView(marginRecoveryState, marginRecovery, { sealing: marginSealing, checking: marginChecking });
  const marginRecoveryKey = `margin:${marginRecovery?.requestId || ''}:${marginRecoveryState}`;
  const marginRecoveryNotice = marginRecoveryShown && marginNoticeHidden !== marginRecoveryKey
    ? <EventNotice severity={['info', 'warning', 'error'].includes(marginRecoveryShown.severity) ? marginRecoveryShown.severity : 'warning'} noticeKey={`margin-request:${accountId}:${symbol}`}
      onClose={() => setMarginNoticeHidden(marginRecoveryKey)}>{`${symbol}: ${marginRecoveryShown.text}`}</EventNotice>
    : null;
  // Demo: the final confirmation is shown only for the current session of the current context; the
  // dialog callbacks of this render are bound to that session id. Live: legacy boolean and callbacks.
  const confirmDemo = protectionGuardRef.current.demo;
  const confirmSession = confirmDemo ? confirmSessionsRef.current.sync(confirmationContext()) : 0;
  const confirmShown = confirmDemo ? Boolean(confirmSession) && confirmApply === confirmSession : confirmApply === true;
  const shownSession = confirmShown ? confirmSession : 0;
  const releaseShownSession = () => setConfirmApply((value) => (value === shownSession ? false : value));
  const cancelConfirmation = confirmDemo
    ? () => { confirmSessionsRef.current.cancel(shownSession); releaseShownSession(); } // never closes a newer session
    : () => setConfirmApply(false);
  const confirmConfirmation = confirmDemo
    ? () => {
      // Claimed synchronously (once) before the existing apply(), which keeps all its own admission checks.
      if (!confirmSessionsRef.current.claim(shownSession, confirmationContext())) return;
      releaseShownSession();
      apply();
    }
    : () => { setConfirmApply(false); apply(); };
  return <>
    {children({ disabled: controlsDisabled, open: toggleMode, protectionReason })}
    {errorNotice}
    {recoveryNotice}
    {marginRecoveryNotice}
    <GridCoinDialog section="PARAMETERS" symbol={symbol} open={mode === 'PARAMETERS'} onClose={closeSettings}>
      <GridPositionBuildFacts plan={row} />
      <GridSettingsFacts facts={gridParameterFacts(row, { coin: coinName(symbol) })} />
    </GridCoinDialog>
    <GridCoinDialog section="PROTECTION" symbol={symbol} open={mode === 'PROTECTION'} onClose={closeSettings} busy={applying}>
      {protectionSettingsReadOnly ? <Alert severity="info">{GRID_PROTECTION_SETTINGS_READ_ONLY}</Alert> : null}
      {settingsDisabled ?<Alert severity="info">Wait for the current grid operation to complete.</Alert> : null}
      <GridProtectionSections protection={<>
        {protectionReason ? <Alert severity="warning">{protectionReason}</Alert> : null}
        {recoveryText ? <Alert severity="warning" action={recoveryState === 'NOT_FOUND' && recovery
          ? <Button color="inherit" size="small" disabled={sealing} onClick={sealOriginal}>{PROTECTION_SEAL_LABEL}</Button> : null}>
          {recoverySent ? `${recoveryText} Sent: ${recoverySent}.` : recoveryText}</Alert> : null}
        <GridSettingsFacts facts={[
          ['Current TP', shownProtection.takeProfit ? money(shownProtection.takeProfit, 8) : '—',
            shownProtection.takeProfit ? (shownProtection.takeProfitExecution === 'LIMIT_MAKER' ? 'Limit · maker' : 'Market · taker') : unconfirmedNote],
          ['Current SL', shownProtection.stopLoss ? money(shownProtection.stopLoss, 8) : '—', shownProtection.stopLoss ? 'Market · taker' : unconfirmedNote],
          ['Mark Price', shownProtection.markPrice ? money(shownProtection.markPrice, 8) : '—', unconfirmedNote],
          ['Liquidation', shownProtection.liquidationPrice ? money(shownProtection.liquidationPrice, 8) : '—', unconfirmedNote],
        ]} />
        <GridCreationProtectionFields
          takeProfit={{ unit: 'USDT', value: tp, disabled: protectionControlsDisabled, onValue: value => editProtectionDraft(() => setTp(value), 'takeProfit') }}
          stopLoss={{ unit: 'USDT', value: sl, disabled: protectionControlsDisabled, helperText: '0 — remove SL for the current cycle',
            onValue: value => editProtectionDraft(() => setSl(value), 'stopLoss') }} />
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
          {currentProtection.stopLoss && !protectionReason ? <Button variant="text" color="warning" disabled={protectionControlsDisabled}
            onClick={() => editProtectionDraft(() => setSl('0'), 'stopLoss')}>Remove SL</Button> : null}
          {submitButtons}
        </Stack>
        {positionOnly ? <Box sx={{ p: 1.5, bgcolor: 'action.hover', borderRadius: 1 }}>
          <Typography fontWeight={800}>TP targeting a positive result for the retained position</Typography>
          {tpSuggestionLoading ? <Typography variant="body2" color="text.secondary">Reconciling position data and the fee rate with the exchange…</Typography> : null}
          {tpSuggestionError ? <Alert severity="warning" sx={{ mt: 1 }}>TP selection is not available: {tpSuggestionError}</Alert> : null}
          {tpSuggestion ? <>
            <Typography variant="body2" sx={{ mt: .5 }}>
              Suggestion: <strong>{money(tpSuggestion.suggestedTakeProfit, 8)} USDT</strong> · calculated result when executed on {tpSuggestion.adverseFillPct}% below TP: <strong>{signedMoneyPrecise(tpSuggestion.adverseNetUsdt)}</strong>.
            </Typography>
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: .5 }}>
              Average price {money(tpSuggestion.averagePrice, 8)} · volume {money(tpSuggestion.quantity, 8)} · taker fee {money(Number(tpSuggestion.takerFeeRate) * 100, 5)}% ({tpSuggestion.feeSource === 'GRID_PLAN' ? 'saved Grid fee rate' : 'account fee rate'}). The entry fee is estimated at the taker rate; realized Grid results and funding are excluded. A larger price deviation may result in a loss.
            </Typography>
            <Button size="small" variant="outlined" sx={{ mt: 1 }} disabled={protectionControlsDisabled} onClick={() => editProtectionDraft(() => setTp(tpSuggestion.suggestedTakeProfit), 'takeProfit')}>Apply TP</Button>
          </> : null}
        </Box> : null}
        {quote && mode === 'PROTECTION' && !protectionQuoteStale ? <Box><Typography variant="body2" color="text.secondary">TP {quote.current?.takeProfit} → {quote.desired?.takeProfit}; SL {quote.current?.stopLoss} → {quote.desired?.stopLoss}</Typography>{positionOnly ? <><Typography variant="body2" fontWeight={800}>Evaluation of the remaining position at TP: {signedMoneyPrecise(quote.estimated?.remainingPositionTakeProfitNetUsdt)}</Typography><Typography variant="caption" color="text.secondary">At TP price: entry is priced by taker, exit is priced {quote.takeProfitExecution === 'LIMIT_MAKER' ? 'PostOnly · maker' : 'taker'}. Without past Grid and funding results. PostOnly execution is not guaranteed.</Typography></> : null}</Box> : null}
      </>} autoMargin={<GridAutoMarginSetting enabled={autoMarginStatus(row).enabled}
        disabled={settingsDisabled || applying || protectionSettingsReadOnly || Boolean(autoMarginReason) || autoMarginUnresolved || !['RUNNING', 'POSITION_ONLY'].includes(row.status)}
        onChange={value => guardedAutoMargin(row, value)}>
        {autoMarginRequest?.recovery ? <GridAutoMarginRecovery recovery={autoMarginRequest.recovery} onCheck={autoMarginRequest.check} onSeal={autoMarginRequest.seal} /> : null}
        {autoMarginReason ? <Alert severity="info" sx={{ mb: 1 }}>{autoMarginReason}</Alert> : null}
        <GridAutoMarginHealth row={row} /></GridAutoMarginSetting>}
      automation={<>
        <GridDownsideControl row={row} disabled={settingsDisabled || applying || protectionSettingsReadOnly} blockedReason={downsideReason} onSave={guardedDownside} request={downsideRequest} />
        <GridBuyStreakControl row={row} disabled={settingsDisabled || applying} readOnly={protectionSettingsReadOnly} blockedReason={buyStreakReason} request={buyStreakRequest} onSave={guardedBuyStreak} />
        {guardedAutomationRequest?.recovery ? <GridSettingRecovery recovery={guardedAutomationRequest.recovery} onCheck={guardedAutomationRequest.check} onSeal={guardedAutomationRequest.seal} /> : null}
        <GridAutomationControls row={row} disabled={settingsDisabled || applying} readOnly={protectionSettingsReadOnly} onConfirmedAutomation={onConfirmedAutomation}
          {...(tradingMode === 'DEMO' ? { tradingMode, blockedReason: automationReason, latestRow: latestAutomationRow } : {})}
          {...(guardedAutomationRequest ? { request: guardedAutomationRequest } : {})} />
      </>} />
    </GridCoinDialog>
    <GridCoinDialog section="MARGIN" symbol={symbol} open={mode === 'MARGIN'} onClose={closeSettings} busy={applying}>
      {/* operation lock stays info; position and margin-mode reasons are warnings. */}
      {mode === 'MARGIN' && marginReason ? <Alert severity={positionState === 'OPEN' && marginReason === MARGIN_BUSY_REASON ? 'info' : 'warning'}>{marginReason}</Alert> : null}
      {mode === 'MARGIN' && marginRecoveryShown ? <GridSettingRecovery recovery={marginRecoveryShown} onCheck={checkMarginOriginal} onSeal={sealMarginOriginal} /> : null}
      {mode === 'MARGIN' ? <GridMarginSettings returns={<GridMarginReturn api={api} symbol={symbol} contextKey={JSON.stringify([row.run_id,row.cycle_generation,position?.side,position?.size,position?.avgPrice,position?.leverage])}
        disabled={controlsDisabled} onDone={onDone}
        {...(protectionGuardRef.current.demo ? { availability: { reason: marginReason, epoch: marginEpoch } } : {})}
        {...(tradingMode === 'DEMO' ? { decimalInput: true } : {})} />}>
        {/* Demo return target accepts comma or dot (text field); Live keeps the number input. */}
        {/* Demo — text input with decimal keyboard (paste of "1,5" is not emptied by the browser),
            same pattern as the SHORT/Neutral margin field; Live — legacy number input. */}
        <GridMarginAmount {...(marginDecimalText ? { slotProps: { htmlInput: { inputMode: 'decimal' } } } : { type: 'number' })}
          disabled={marginControlsDisabled} value={amount} helperText={marginAmountError}
          onChange={event => editMarginAmount(event.target.value)}>{submitButtons}</GridMarginAmount>
      {quote && mode === 'MARGIN' && !marginQuoteStale ? <>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4,minmax(0,1fr))' }, gap: 1.5, mt: 1.5 }}>
          {[
            ['Add', `${money2(quote.amountUsdt)} USDT`],
            ['Position quantity', money(quote.current?.quantity, 8)],
            ['Current liquidation price', displayedProtection.liquidationPrice ? formatPositionPrice(displayedProtection.liquidationPrice) : '—'],
            ['Liquidation price after top-up', estimatedMarginLiquidation ? `≈ ${formatPositionPrice(estimatedMarginLiquidation)}` : '—'],
          ].map(([label, value]) => <Box key={label}><Typography variant="caption" color="text.secondary">{label}</Typography><Typography fontWeight={800}>{value}</Typography></Box>)}
        </Box>
        <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
          Volume, average price, Grid orders and Stop Loss will not change. The new liquidation price is an approximate estimate without adjustment for maintenance margin, risk level and funding; the exact value will appear after recalculation {marginQuoteExchange}.
        </Typography>
      </> : null}
      </GridMarginSettings> : null}
    </GridCoinDialog>
    <ConfirmationDialog
      open={confirmShown}
      title={`${mode === 'MARGIN' ? 'Add margin' : 'Edit TP/SL'} · ${symbol}`}
      description={mode === 'MARGIN'
        ? `${money2(quote?.amountUsdt)} USDT will be added to the position without changing the volume.`
        : 'CoinHelm will replace position protection levels on the exchange.'}
      details={quote ? (mode === 'MARGIN' ? [
        `Liquidation: ${displayedProtection.liquidationPrice ? formatPositionPrice(displayedProtection.liquidationPrice) : '—'} → approximately ${estimatedMarginLiquidation ? formatPositionPrice(estimatedMarginLiquidation) : '—'}.`,
        'Position volume, average price, Grid orders and Stop Loss will not change.',
        `Approximate estimate without adjustment for maintenance margin, risk level and funding. CoinHelm will show the exact new liquidation price after confirmation of ${marginQuoteExchange}.`,
      ] : [
        `Take Profit: ${quote.current?.takeProfit || '—'} → ${quote.desired?.takeProfit || '—'}.`,
        `Stop Loss: ${quote.current?.stopLoss || '—'} → ${quote.desired?.stopLoss || '—'}.`,
        ...(positionOnly ? [
          `Valuation of the remaining position at the price TP: ${signedMoneyPrecise(quote.estimated?.remainingPositionTakeProfitNetUsdt)}.`,
          'TP will act as a Market close. The actual result depends on the execution price, fees and funding.',
        ] : []),
      ]) : []}
      confirmLabel={mode === 'MARGIN' ? 'Add margin' : 'Apply TP/SL'}
      confirmColor="warning"
      confirmDisabled={disabled || (mode === 'PROTECTION' && (protectionQuoteStale || recoveryBlocked)) || marginQuoteStale || (mode === 'MARGIN' && marginHold)}
      busy={applying}
      onCancel={cancelConfirmation}
      onConfirm={confirmConfirmation}
    />
  </>;
}

function GridSetupForm({ draft, setDraft: setDraftRaw, quote, setQuote, options, busy, workerOnline, liveBlocked,
  launchBlocked = false, onCalculate, onSave, onStart, adding = false, blockedSymbols = [], maxCoins = MAX_COINS, tradingMode }) {
  const { accountId } = useAccount();
  const operationLocked = useGridOperations().blocked(accountId);
  const setDraft = update => setDraftRaw(current => normalizeGridAutomationDraft(update(current)));
  const selected = draft.symbols.filter(row => row.enabled).map(row => row.symbol);
  const occupiedSelection = selected.filter(symbol => blockedSymbols.includes(symbol));
  const startBlocked = !workerOnline || liveBlocked || launchBlocked || occupiedSelection.length > 0;
  const set = (key,value) => { setDraft(current => ({...current,[key]:value})); setQuote(null); };
  const setSymbol = (symbol,key,value) => { setDraft(current => ({...current,symbols:current.symbols.map(row => row.symbol===symbol ? {...row,[key]:value} : row)})); setQuote(null); };
  const selectSymbols = (values) => {
    const wanted = values;
    setDraft(current => {
      const rows = [...current.symbols];
      wanted.forEach(symbol => { if (!rows.some(row => row.symbol===symbol)) rows.push({symbol,enabled:true,sellStrategy:'POSITION_AVERAGE',investmentUsdt:current.investmentMode==='ALL' ? current.sharedInvestmentUsdt : '0',stopLossPct:current.stopLossMode==='ALL' ? current.stopLossPct : null}); });
      return {...current,symbols:rows.map(row => ({...row,enabled:wanted.includes(row.symbol)}))};
    });
    setQuote(null);
  };
  const count = key => value => set(key, value === '' ? '' : Number(value));
  const pairsSelected = draft.symbols.some(row => row.enabled && row.sellStrategy === 'SOURCE_PAIRS_V1');
  const explicitOnly = draft.positionBuildMode === 'GRADUAL' || pairsSelected;
  const geometryMode = explicitOnly ? 'EXPLICIT' : (draft.geometryMode || 'EXPLICIT');
  return <GridCreationForm
    hideStep={geometryMode !== 'EXPLICIT'}
    draft={draft} change={set} busy={Boolean(busy)} disabled={operationLocked}
    symbols={{ options, value: selected, onChange: selectSymbols, blocked: blockedSymbols, max: maxCoins }}
    budget={draft.investmentMode === 'ALL' ? {
      value: draft.sharedInvestmentUsdt, helperText: 'Margin per coin.',
      onValue: value => {
        set('sharedInvestmentUsdt', value);
        setDraft(current => ({ ...current, symbols: current.symbols.map(row => row.enabled ? { ...row, investmentUsdt: value } : row) }));
      },
    } : null}
    budgetOptions={<TextField select size="small" label="Budget distribution" value={draft.investmentMode}
      onChange={event => set('investmentMode', event.target.value)}>
      <MenuItem value="ALL">Same value for all</MenuItem><MenuItem value="PER_SYMBOL">Separately for each coin</MenuItem>
    </TextField>}
    coinDetails={<>
      {occupiedSelection.length ? <Alert severity="warning">Remove coins already in use: {occupiedSelection.join(', ')}.</Alert> : null}
      {selected.length ? <>
      <TableContainer><Table size="small"><TableHead><TableRow><TableCell>Coin</TableCell><TableCell>SELL strategy</TableCell><TableCell>First entry price</TableCell>{draft.investmentMode === 'PER_SYMBOL' ? <TableCell>Margin, USDT</TableCell> : null}{draft.stopLossEnabled && draft.stopLossMode === 'PER_SYMBOL' ? <TableCell>SL below center, %</TableCell> : null}</TableRow></TableHead><TableBody>{draft.symbols.filter((row) => row.enabled).map((row) => <TableRow key={row.symbol}><TableCell fontWeight={900}>{row.symbol}</TableCell><TableCell><TextField select size="small" label="Closing mode" value={row.sellStrategy || 'POSITION_AVERAGE'} onChange={event => setSymbol(row.symbol, 'sellStrategy', event.target.value)}>{gridSellStrategies.map(item => <MenuItem key={item.value} value={item.value}>{item.label}</MenuItem>)}</TextField></TableCell><TableCell><TextField size="small" type="number" label="BUY below market, USDT" value={row.entryPrice ?? ''} onChange={(event) => setSymbol(row.symbol, 'entryPrice', event.target.value || null)} helperText="Leave blank for Market. A specified price uses Limit PostOnly; subsequent cycles use Market." /><Box sx={{ mt: 1 }}><GridEntryQuote symbol={row.symbol} /></Box></TableCell>{draft.investmentMode === 'PER_SYMBOL' ? <TableCell><TextField size="small" type="number" value={row.investmentUsdt} onChange={(event) => setSymbol(row.symbol, 'investmentUsdt', event.target.value)} /></TableCell> : null}{draft.stopLossEnabled && draft.stopLossMode === 'PER_SYMBOL' ? <TableCell><TextField size="small" type="number" value={row.stopLossPct ?? ''} onChange={(event) => setSymbol(row.symbol, 'stopLossPct', event.target.value || null)} /></TableCell> : null}</TableRow>)}</TableBody></Table></TableContainer>
      <Typography variant="body2" color="text.secondary">Different coins on the same account can use different strategies. The strategy is saved for later cycles; saving this form does not change a running coin’s strategy. One coin, one Grid.</Typography>
      {gridSellStrategies.map((strategy) => <Typography key={strategy.value} variant="caption" display="block" color="text.secondary">{strategy.description}</Typography>)}

      </> : null}
    </>}
    gridFields={<>
      <TextField select size="small" label="Grid geometry" value={geometryMode} disabled={explicitOnly}
        helperText={draft.positionBuildMode === 'GRADUAL' ? 'Gradual build requires an explicit step and cell counts.' : pairsSelected ? 'The “By pairs” strategy requires an explicit step and cell counts.' : geometryMode === 'AUTO' ? 'The step is chosen automatically: the smallest one where every cell earns at least the minimum profit.' : geometryMode === 'MANUAL' ? 'You set the full grid width; step = width / number of cells.' : 'You set the step, the number of BUY cells and the number of SELL cells.'}
        onChange={event => set('geometryMode', event.target.value)}>
        <MenuItem value="EXPLICIT">Explicit: step, BUY and SELL</MenuItem>
        <MenuItem value="AUTO">Automatic: step from minimum profit</MenuItem>
        <MenuItem value="MANUAL">Manual range: width and number of cells</MenuItem>
      </TextField>
      {geometryMode === 'EXPLICIT' ? <>
      <GridCreationNumber label="Number of BUY cells" value={draft.buyCells}
        inputProps={{ min: 1, max: 40, step: 1 }} helperText="Orders are below the entry price at the start." onValue={count('buyCells')} />
      <GridCreationNumber label="Number of SELL cells" value={draft.sellCells}
        inputProps={{ min: 1, max: 40, step: 1 }} helperText="Includes one cell reserved for the overall TP: 10 = 9 SELL + 1 TP." onValue={count('sellCells')} />
      </> : <>
      <GridCreationNumber label="Total cells (even)" value={draft.gridCount}
        inputProps={{ min: 4, max: 40, step: 2 }} helperText="From 4 to 40: half BUY below the entry, half SELL above." onValue={count('gridCount')} />
      {geometryMode === 'MANUAL' ? <GridCreationNumber label="Full grid width, %" value={draft.rangePct ?? ''}
        inputProps={{ min: 0, step: 0.1 }} helperText="Total from the lowest to the highest level, without leverage." onValue={value => set('rangePct', value)} /> : null}
      </>}
      <TextField select size="small" label="Cycles" value={draft.maxCycles == null ? 'UNLIMITED' : 'LIMITED'}
        onChange={event => set('maxCycles', event.target.value === 'UNLIMITED' ? null : 1)}>
        <MenuItem value="UNLIMITED">No limit · ∞</MenuItem><MenuItem value="LIMITED">Limit cycle count</MenuItem>
      </TextField>
      {draft.maxCycles != null ? <GridCreationNumber label="Maximum cycles per coin" value={draft.maxCycles}
        inputProps={{ min: 1, step: 1 }} helperText="The initial entry is cycle 1. Grid cells do not count as cycles." onValue={count('maxCycles')} /> : null}
    </>}
    showDemoFees={tradingMode === 'DEMO'}
    feeChange={(key, value) => set(key, value || null)}
    protectionFields={<GridCreationProtectionFields
      takeProfit={geometryMode === 'EXPLICIT' ? {
        value: draft.takeProfitPct, inputProps: { min: 0, step: 0.01 },
        helperText: 'Relative to the last closing SELL. Leave blank for TP 0.5% above it. The calculation shows the last order price.',
        onValue: value => set('takeProfitPct', value),
      } : {
        label: 'TP buffer, % above the top level', value: draft.takeProfitBufferPct ?? '0.10', inputProps: { min: 0, step: 0.01 },
        helperText: 'Take Profit is placed above the top grid level by this percentage. Default 0.1%.',
        onValue: value => set('takeProfitBufferPct', value),
      }}
      stopLoss={draft.stopLossMode === 'ALL' ? {
        value: draft.stopLossPct, disabled: !draft.stopLossEnabled, helperText: 'Below the Grid center.',
        onValue: value => set('stopLossPct', value || null),
      } : null}>
      <FormControlLabel label="Stop Loss" control={<Switch checked={draft.stopLossEnabled}
        onChange={event => {
          const enabled = event.target.checked;
          setDraft(current => {
            const next = withGridStopLoss(current, enabled);
            return adding ? { ...next, sessionProfitProtectionEnabled: current.sessionProfitProtectionEnabled } : next;
          });
          setQuote(null);
        }} />} />
        <TextField select size="small" disabled={!draft.stopLossEnabled} label="Stop Loss input mode"
          value={draft.stopLossMode} onChange={event => set('stopLossMode', event.target.value)}>
          <MenuItem value="ALL">Same percentage for all</MenuItem><MenuItem value="PER_SYMBOL">Separately for each coin</MenuItem>
        </TextField>
    </GridCreationProtectionFields>}
    protectionDetails={<>
      <TextField size="small" type="number" label="Margin buffer over the grid, USDT" value={draft.marginBufferUsdt ?? '0'}
        inputProps={{ min: 0, step: 1 }} onChange={(event) => set('marginBufferUsdt', event.target.value === '' ? '0' : event.target.value)}
        helperText="Per coin. Moved into the position margin right after entry and pushes liquidation away; does not change the entry or cell size. Demo only for now." sx={{ mb: 2 }} />
      <GridBuyStreakControl draft={draft} disabled={Boolean(busy)} onChange={(value) => set('buyStreakLimit', value)} />
      <FormControlLabel label="BUY grid exit protection" control={<Switch checked={Boolean(draft.downsideProtectionEnabled)} onChange={(event) => set('downsideProtectionEnabled', event.target.checked)} />} />
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>2 steps below the lower BUY, close the entire volume at once, if the earnings cover the loss, funding and exit fees. The following cycles are allowed according to the limit.</Typography>
      <TextField size="small" type="number" label="Profit buffer, % of budget" value={draft.downsideProfitBufferPct ?? '0'} disabled={!draft.downsideProtectionEnabled} onChange={(event) => set('downsideProfitBufferPct', event.target.value)} helperText="0% - any strictly positive result after expenses" sx={{ mb: 2 }} />
      <Box component="fieldset" disabled={adding} sx={{ border: 0, p: 0, m: 0 }}>
      <FormControlLabel control={<Switch checked={draft.sessionProfitProtectionEnabled} disabled={adding || !draft.stopLossEnabled} onChange={(event) => set('sessionProfitProtectionEnabled', event.target.checked)} />} label="Profit protection for the entire Grid session" />
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>Thresholds are calculated based on the amount of planned Stop Loss risks. Protection is only available when SL is enabled.</Typography>
      <GridCreationFields>
        <TextField disabled={adding || !draft.sessionProfitProtectionEnabled} type="number" label="Activation profit, % of SL" value={draft.sessionProfitActivationRiskPct} onChange={(event) => set('sessionProfitActivationRiskPct', event.target.value)} />
        <TextField disabled={adding || !draft.sessionProfitProtectionEnabled} type="number" label="Retain, % of peak" value={draft.sessionProfitRetainPeakPct} onChange={(event) => set('sessionProfitRetainPeakPct', event.target.value)} />
        <TextField disabled={adding || !draft.sessionProfitProtectionEnabled} type="number" label="Max. giveback, % of SL" value={draft.sessionProfitMaxGivebackRiskPct} onChange={(event) => set('sessionProfitMaxGivebackRiskPct', event.target.value)} />
        <TextField disabled={adding || !draft.sessionProfitProtectionEnabled} type="number" label="Profit target, USDT" value={draft.sessionEnoughProfitUsdt ?? ''} helperText="Will remove Grid orders, leaving positions with TP/SL" onChange={(event) => set('sessionEnoughProfitUsdt', event.target.value || null)} />
      </GridCreationFields>
      </Box>
      {adding ? <Typography variant="body2" color="text.secondary">Profit protection applies to the entire current session; its settings are saved.</Typography> : null}
    </>}
    automation={
      <Stack spacing={1}>
        <Typography fontWeight={800}>Grid automation</Typography>
        <GridAutomationSwitches values={draft.automationControls} disabled={Boolean(busy) || !draft.symbols.some(row => row.enabled)} shiftDisabled={draft.symbols.filter(row => row.enabled).every(row => row.sellStrategy === 'SOURCE_PAIRS_V1')}
          disabledReason={gridAutomationSetupDisabledReason({ busy, operationLocked, symbols: draft.symbols })}
          onChange={(control, enabled) => set('automationControls', { ...draft.automationControls, [control]: enabled })} />
        <Typography variant="body2" color="text.secondary">Settings apply to all selected coins after launch. Shift aligns BUY and SELL using the original Grid step.</Typography>
        <Typography variant="body2" color="text.secondary">{longReplenishmentHelp}</Typography>
      </Stack>
    }
    canCalculate={selected.length > 0} onCalculate={onCalculate} onSave={onSave} adding={adding}
    canStart={Boolean(quote?.normal && !startBlocked)}
    onStart={onStart}
    feedback={!quote?.normal ? <Typography variant="caption" color="text.secondary">Starting requires a valid calculation for every coin.</Typography> : null}
    result={quote?.plans?.length ? [<QuoteFunds key="funds" quote={quote} />, ...quote.plans.map(plan => <PlanCard key={plan.symbol} plan={plan} />)] : null}
  />;
}

function GridWorkspace({ accountId, tradingMode, exchange }) {
  const [gridType, setGridType] = useState('LONG');
  const savedSigned = readGridWorkspace(accountId).neutralData;
  const [neutralState, setNeutralState] = useState(() => ({ loaded: Boolean(savedSigned), runs: (savedSigned?.runs || (savedSigned?.run && savedSigned.run.status !== 'STOPPED' ? [{ run: savedSigned.run }] : [])).map(item => item.run) }));
  const lifebuoyHistory = useLifebuoyHistory([accountId]);
  const { api, account } = useAccount();
  const operations = useGridOperations();
  const operationLocked = operations.blocked(accountId);
  const navigate = useNavigate();
  const restored = useRef(readGridWorkspace(accountId)).current;
  const [restoredStopRequest] = useState(() => tradingMode === 'DEMO' ? readStopRequest(accountId) : null);
  const stopSubmitRef = useRef(restoredStopRequest);
  const [restoredKeepRequest] = useState(() => tradingMode === 'DEMO' ? readSymbolActionRequest(accountId) : null);
  const keepSubmitRef = useRef(restoredKeepRequest);
  // Liveness of THIS GridWorkspace instance (key account.id:tradingMode). A Demo KEEP/STOP POST
  // started by an instance that has since unmounted (A→B→A) must not touch the shared durable
  // record or UI owned by the newer instance; the newer instance resolves it via status recovery.
  const workspaceMountedRef = useRef(true);
  useEffect(() => { workspaceMountedRef.current = true; return () => { workspaceMountedRef.current = false; }; }, []);
  // Demo RESTART acceptance reminder is emitted once per original request UUID
  // (this instance), plus the persisted startNotified flag across reload/remount.
  const restartNotifiedRef = useRef(new Set());
  const [restoredCycleRequest] = useState(() => tradingMode === 'DEMO' && !restoredStopRequest ? readCycleRequest(accountId) : null);
  const [data, setData] = useState(restored.data || null);
  // latest confirmed Grid state for callback-time re-checks (updated during render).
  const gridDataRef = useRef(data);
  gridDataRef.current = data;
  const [draft, setDraft] = useState(() => restored.data ? explicitGridDraft(restored.data.config) : null);
  const [gridLoading, setGridLoading] = useState(!restored.data);
  const [gridError, setGridError] = useState('');
  const [completedHistory, setCompletedHistory] = useState(restored.completedHistory || []);
  const [workingGridEconomics, setWorkingGridEconomics] = useState(restored.workingGridEconomics || []);
  const [pairEconomics, setPairEconomics] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(!restored.completedHistory);
  const [historyError, setHistoryError] = useState('');
  const [cycleReport, setCycleReport] = useState(null);
  const [cycleReportLoading, setCycleReportLoading] = useState(false);
  const [cycleReportError, setCycleReportError] = useState('');
  const reportRequestRef = useRef(0);
  const openCycleReport = async (row, { refresh = false } = {}) => {
    const requestId = ++reportRequestRef.current;
    if (!refresh) {
      setCycleReport({ cycle: row, plan: {}, levels: [], orders: [] });
      setCycleReportLoading(true);
    }
    setCycleReportError('');
    try {
      const result = await api.getMultiGridCycleReport(accountId, row.run_id, row.symbol, row.cycle_number);
      if (reportRequestRef.current === requestId) setCycleReport(result);
    } catch (error) {
      if (reportRequestRef.current === requestId) setCycleReportError(error.message);
    } finally {
      if (reportRequestRef.current === requestId) setCycleReportLoading(false);
    }
  };
  const closeCycleReport = () => {
    reportRequestRef.current += 1;
    setCycleReport(null);
    setCycleReportLoading(false);
  };
  const [quote, setQuote] = useState(null);
  const [busy, setBusy] = useState(restoredStopRequest ? 'stop-all-recovery' : restoredCycleRequest ? 'cycle-policy-recovery' : restoredKeepRequest ? 'keep-recovery' : '');
  const [notice, setNotice] = useState(restoredStopRequest ? { severity: 'info', text: 'Checking the original stop command. No duplicate command is sent.' } : restoredCycleRequest ? { severity: 'info', text: 'Checking the original cycle command. No duplicate command is sent.' } : restoredKeepRequest ? { severity: 'warning', text: symbolActionRecoveryNotice(restoredKeepRequest.kind) } : null);
  const [creationOpen, setCreationOpen] = useState(false);
  const [neutralSetupBusy, setNeutralSetupBusy] = useState(false);
  const [neutralSetupContainer, setNeutralSetupContainer] = useState(null);
  const [addDraft,setAddDraft] = useState(null);
  const addDraftRef = useRef(null);
  const [addQuote,setAddQuote] = useState(null);
  const [addAvailability,setAddAvailability] = useState([]);
  const [addError,setAddError] = useState('');
  const [additionPending,setAdditionPending] = useState(null);
  const editAddDraft = (update) => {
    setAddQuote(null);
    setAddDraft(current => {
      const next = typeof update === 'function' ? update(current) : update;
      addDraftRef.current = next; return next;
    });
  };
  const [positions, setPositions] = useState(restored.positions || []);
  const [positionsLoading, setPositionsLoading] = useState(!restored.positions);
  const [positionsError, setPositionsError] = useState('');
  const [positionsSnapshotAvailable, setPositionsSnapshotAvailable] = useState(Boolean(restored.positionsSnapshotAvailable));
  const [exchangeOrders, setExchangeOrders] = useState(restored.exchangeOrders || []);
  const [exchangeSnapshotAvailable, setExchangeSnapshotAvailable] = useState(Boolean(restored.exchangeSnapshotAvailable));
  const [ordersLoading, setOrdersLoading] = useState(!restored.exchangeOrders);
  const [ordersError, setOrdersError] = useState('');
  useEffect(() => {
    saveGridWorkspace(accountId, { data, completedHistory, workingGridEconomics, positions,
      positionsSnapshotAvailable, exchangeOrders, exchangeSnapshotAvailable });
  }, [accountId, data, completedHistory, workingGridEconomics, positions, positionsSnapshotAvailable, exchangeOrders, exchangeSnapshotAvailable]);
  const requestsInFlightRef = useRef({ grid: 0, history: 0, positions: 0, orders: 0 });
  const requestIdRef = useRef({ grid: 0, history: 0, positions: 0, orders: 0 });
  const [symbolAction, setSymbolAction] = useState(null);
  // Demo KEEP → existing TP/SL editor handoff (identity to re-check, never a KEEP authorization).
  const [keepProtectionEdit, setKeepProtectionEdit] = useState(null);
  const keepProtectionEditRef = useRef(null);
  const keepProtectionSeqRef = useRef(0);
  const keepReturnGateRef = useRef({ blocked: true, otherOperationOpen: true });
  const [restoreKey, setRestoreKey] = useState(null);
  const [lifebuoyKey, setLifebuoyKey] = useState(null);
  const [buyCommands, setBuyCommands] = useState(() => tradingMode === 'DEMO' ? readBuyRequests(accountId) : {});
  const buyCommandsRef = useRef(buyCommands);
  const updateBuyCommand = (operation, remove = false) => {
    const current = buyCommandsRef.current;
    if (current[operation.symbol] && current[operation.symbol].requestId !== operation.requestId) return;
    const next = { ...current };
    if (remove) { delete next[operation.symbol]; clearBuyRequest(operation); }
    else { next[operation.symbol] = operation; saveBuyRequest(operation, undefined, true); }
    buyCommandsRef.current = next; setBuyCommands(next);
  };
  const [cycleCommand, setCycleCommand] = useState(restoredCycleRequest);
  const [stopCommand, setStopCommand] = useState(restoredStopRequest);
  const [symbolCommand, setSymbolCommand] = useState(restoredKeepRequest);
  const [confirmation, setConfirmation] = useState(null);
  const liveBlocked = tradingMode === 'LIVE' && data?.liveTradingEnabled === false;
  const loadGrid = useCallback(async (initial = false, quiet = false) => {
    if (quiet && requestsInFlightRef.current.grid) return null;
    requestsInFlightRef.current.grid += 1;
    const requestId = requestIdRef.current.grid + 1;
    requestIdRef.current.grid = requestId;
    if (initial && !restored.data) setGridLoading(true);
    // A previous state-load error stays visible with the last confirmed state while
    // this read is pending; it is cleared only once the current response is accepted.
    try {
      const response = await api.getMultiGridState(false);
      if (requestId !== requestIdRef.current.grid) return null;
      setGridError('');
      setData((previous) => retainConfirmedGridMargin({ ...response, gridSnapshotRequestId: requestId }, previous));
      setGridLoading(false);
      if (initial || response.running) setDraft((current) => explicitGridDraft(response.config, current?.geometryMode));
      // Exchange margin history must not delay the operational state or controls.
      if (response.state && exchange === 'BINANCE') {
        const enriched = await api.getMultiGridState();
        if (requestId !== requestIdRef.current.grid) return null;
        setData({ ...enriched, gridSnapshotRequestId: requestId });
      }
      return response;
    } catch (error) {
      if (requestId === requestIdRef.current.grid) setGridError(error.message);
      return null;
    } finally {
      requestsInFlightRef.current.grid = Math.max(0, requestsInFlightRef.current.grid - 1);
      if (requestId === requestIdRef.current.grid) setGridLoading(false);
    }
  }, [exchange]);
  const loadHistory = useCallback(async (initial = false, quiet = false, forceCompleted = false) => {
    if (quiet && requestsInFlightRef.current.history) return null;
    requestsInFlightRef.current.history += 1;
    const requestId = requestIdRef.current.history + 1;
    requestIdRef.current.history = requestId;
    if (initial && !restored.completedHistory) setHistoryLoading(true);
    setHistoryError('');
    try {
      const response = await api.getMultiGridHistory(accountId, !quiet || forceCompleted || exchange !== 'BINANCE');
      if (requestId !== requestIdRef.current.history) return null;
      if (response.items) setCompletedHistory(response.items);
      setWorkingGridEconomics(previous => retainWorkingEconomics(response.workingItems || [], previous));
      return response;
    } catch (error) {
      if (requestId === requestIdRef.current.history) setHistoryError(error.message);
      return null;
    } finally {
      requestsInFlightRef.current.history = Math.max(0, requestsInFlightRef.current.history - 1);
      if (requestId === requestIdRef.current.history) setHistoryLoading(false);
    }
  }, [accountId, exchange, api]);
  const neutralHistoryIds = useRef(new Set());
  useEffect(() => {
    if (!neutralState.loaded) return;
    const next = new Set(neutralState.runs.map(run => run.id));
    const stopped = [...neutralHistoryIds.current].some(id => !next.has(id));
    neutralHistoryIds.current = next;
    if (stopped) void loadHistory(false);
  }, [neutralState, loadHistory]);
  const loadPositions = useCallback(async (initial = false, quiet = false) => {
    if (quiet && requestsInFlightRef.current.positions) return null;
    requestsInFlightRef.current.positions += 1;
    const requestId = requestIdRef.current.positions + 1;
    requestIdRef.current.positions = requestId;
    if (initial && !restored.positions) setPositionsLoading(true);
    // A previous positions-load error (and every control gated on it) stays in place while
    // this read is pending; it is cleared only once the current response is accepted.
    try {
      const response = await api.getDashboardPositions(accountId);
      if (requestId !== requestIdRef.current.positions) return null;
      setPositionsError('');
      setPositions(response.positions || []);
      setPositionsSnapshotAvailable(true);
      return response;
    } catch (error) {
      if (requestId === requestIdRef.current.positions) {
        setPositionsError(error.message);
        setPositionsSnapshotAvailable(false);
      }
      return null;
    } finally {
      requestsInFlightRef.current.positions = Math.max(0, requestsInFlightRef.current.positions - 1);
      if (requestId === requestIdRef.current.positions) setPositionsLoading(false);
    }
  }, [accountId]);
  const loadOrders = useCallback(async (initial = false, quiet = false) => {
    if (quiet && requestsInFlightRef.current.orders) return null;
    requestsInFlightRef.current.orders += 1;
    const requestId = requestIdRef.current.orders + 1;
    requestIdRef.current.orders = requestId;
    if (initial && !restored.exchangeOrders) setOrdersLoading(true);
    setOrdersError('');
    try {
      const response = await api.getDashboardOpenOrders(accountId);
      if (requestId !== requestIdRef.current.orders) return null;
      setExchangeOrders(response.openOrders || []);
      setExchangeSnapshotAvailable(true);
      return response;
    } catch (error) {
      if (requestId === requestIdRef.current.orders) {
        setOrdersError(error.message);
        setExchangeSnapshotAvailable(false);
      }
      return null;
    } finally {
      requestsInFlightRef.current.orders = Math.max(0, requestsInFlightRef.current.orders - 1);
      if (requestId === requestIdRef.current.orders) setOrdersLoading(false);
    }
  }, [accountId]);
  const load = useCallback(async (initial = false, quiet = false) => Promise.all([
    loadGrid(initial, quiet),
    loadHistory(initial, quiet),
    loadPositions(initial, quiet),
    loadOrders(initial, quiet),
  ]), [loadGrid, loadHistory, loadOrders, loadPositions]);
  const refreshPositionData = useCallback(() => Promise.all([
    loadPositions(false), loadOrders(false),
  ]), [loadOrders, loadPositions]);
  useEffect(() => { load(true); }, [load]);
  useEffect(() => {
    const timer = window.setInterval(() => { if (document.visibilityState !== 'hidden') loadHistory(false, true, true); }, 30000);
    return () => window.clearInterval(timer);
  }, [loadHistory]);
  useEffect(() => {
    if (!data?.running || !['BYBIT', 'BINANCE'].includes(exchange)) {
      setPairEconomics([]);
      return undefined;
    }
    let active = true;
    let busy = false;
    const refresh = async () => {
      if (busy || document.visibilityState === 'hidden') return;
      busy = true;
      try {
        const response = await api.getMultiGridEconomics(accountId);
        if (active) setPairEconomics(response.items || []);
      } catch {
        if (active) setPairEconomics([]);
      } finally { busy = false; }
    };
    refresh();
    const timer = window.setInterval(refresh, 30000);
    return () => { active = false; window.clearInterval(timer); };
  }, [accountId, api, data?.running, exchange, tradingMode]);
  useEffect(() => {
    if (data?.running) setQuote(null);
  }, [data?.running]);
  // Refresh a visible idle Demo page too, so another tab's session can appear.
  useEffect(() => {
    if (!data?.running && tradingMode !== 'DEMO') return undefined;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      if (data?.running) load(false, true);
      else loadGrid(false, true);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [data?.running, tradingMode, load, loadGrid]);
  useEffect(() => {
    let active = true;
    const timers = new Set();
    const later = (operation, delay) => {
      const timer = window.setTimeout(() => { timers.delete(timer); poll(operation); }, delay);
      timers.add(timer);
    };
    const poll = async (operation) => {
      try {
        const command = await api.getMultiGridBuyRequest(operation);
        if (!active) return;
        if (command.symbol !== operation.symbol || !Number.isSafeInteger(command.commandId) ||
            (operation.commandId && command.commandId !== operation.commandId)) throw new Error(buyRequestNotice);
        if (['DONE', 'ERROR'].includes(command.status)) {
          await load(false);
          if (!active) return;
          updateBuyCommand(operation, true);
          setNotice({ severity: command.status === 'DONE' ? 'success' : 'error',
            text: command.status === 'DONE' ? operation.successText : command.error || 'The BUY command failed.' });
        } else if (!operation.commandId) updateBuyCommand({ ...operation, commandId: command.commandId });
        else later(operation, 600);
      } catch {
        if (!active) return;
        setNotice({ severity: 'warning', text: buyRequestNotice });
        later(operation, 2000);
      }
    };
    for (const operation of Object.values(buyCommands)) later(operation, 300);
    return () => { active = false; for (const timer of timers) window.clearTimeout(timer); };
  }, [buyCommands, load]);
  useEffect(() => {
    if (!cycleCommand) return undefined;
    let active = true;
    let timer = null;
    const poll = async () => {
      try {
        const command = cycleCommand.requestId && !cycleCommand.commandId
          ? await api.getMultiGridCycleRequest(cycleCommand.requestId)
          : await api.getMultiGridCommand(cycleCommand.commandId);
        if (!active) return;
        if (cycleCommand.requestId && !cycleCommand.commandId) {
          const identified = { ...cycleCommand, commandId: command.commandId };
          saveCycleRequest(identified);
          setCycleCommand(identified);
          return;
        }
        if (command.status === 'ERROR') {
          if (cycleCommand.requestId) clearCycleRequest(cycleCommand);
          setNotice({ severity: 'error', text: command.error || 'Failed to change cycle continuation.' });
          setCycleCommand(null); setBusy('');
          return;
        }
        if (command.status === 'DONE') {
          await load(false);
          if (!active) return;
          if (cycleCommand.requestId) clearCycleRequest(cycleCommand);
          setNotice({ severity: 'success', text: cycleCommand.successText });
          setCycleCommand(null); setBusy('');
          return;
        }
        timer = window.setTimeout(poll, 600);
      } catch (error) {
        if (!active) return;
        if (cycleCommand.requestId) {
          setNotice({ severity: 'warning', text: 'The response is unconfirmed. Checking the original cycle command; no duplicate command is sent.' });
        } else setNotice({ severity: 'warning', text: `The setting is being saved, but status verification is temporarily unavailable: ${error.message}` });
        timer = window.setTimeout(poll, 2000);
      }
    };
    timer = window.setTimeout(poll, 300);
    return () => { active = false; window.clearTimeout(timer); };
  }, [cycleCommand, load]);
  useEffect(() => {
    if (!stopCommand || (!stopCommand.requestId && stopCommand.commandDone)) return undefined;
    let active = true;
    let timer = null;
    const poll = async () => {
      try {
        if (stopCommand.requestId) {
          const command = await api.getMultiGridStopRequest(stopCommand.requestId);
          if (!active) return;
          if (command.runId !== stopCommand.runId || !command.commandId
            || (stopCommand.commandId && command.commandId !== stopCommand.commandId)) {
            throw new Error('The Grid session has changed. Refresh the confirmation.');
          }
          if (command.status === 'ERROR') {
            clearStopRequest(stopCommand); stopSubmitRef.current = null;
            setNotice({ severity: 'error', text: command.error || 'Failed to stop Grid.' });
            setStopCommand(null); setBusy(''); await load(false); return;
          }
          if (command.status === 'DONE' && command.runStatus === 'STOPPED') {
            await load(false); if (!active) return;
            clearStopRequest(stopCommand); stopSubmitRef.current = null;
            setNotice({ severity: 'success', text: 'The original Grid session stop is confirmed: orders cancelled, positions closed.' });
            setStopCommand(null); setBusy(''); return;
          }
          const identified = { ...stopCommand, commandId: command.commandId, commandDone: command.status === 'DONE' };
          saveStopRequest(identified);
          if (stopCommand.commandId !== identified.commandId || stopCommand.commandDone !== identified.commandDone) setStopCommand(identified);
          setNotice({ severity: 'info', text: command.status === 'DONE'
            ? 'The command was sent to the exchange. We are waiting for the cancellation of orders and the complete closure of positions...'
            : 'Stopping the Grid... Buttons will remain unavailable until confirmed completion.' });
          timer = window.setTimeout(poll, 600); return;
        }
        const command = await api.getMultiGridCommand(stopCommand.commandId);
        if (!active) return;
        if (command.status === 'ERROR') {
          await load(false);
          if (!active) return;
          setNotice({ severity: 'error', text: command.error || 'Failed to stop Grid.' });
          setStopCommand(null); setBusy('');
          return;
        }
        if (command.status === 'DONE') {
          setStopCommand((current) => current ? { ...current, commandDone: true } : null);
          setNotice({ severity: 'info', text: 'The command was sent to the exchange. We are waiting for the cancellation of orders and the complete closure of positions...' });
          await load(false);
          return;
        }
        timer = window.setTimeout(poll, 600);
      } catch (error) {
        if (!active) return;
        setNotice({ severity: 'warning', text: stopCommand.requestId
          ? 'The response is unconfirmed. Checking the original stop command; no duplicate command is sent.'
          : `Stopping continues, but status check is temporarily unavailable: ${error.message}` });
        timer = window.setTimeout(poll, 2000);
      }
    };
    timer = window.setTimeout(poll, 300);
    return () => { active = false; window.clearTimeout(timer); };
  }, [load, stopCommand]);
  useEffect(() => {
    if (!stopCommand || stopCommand.requestId || data?.running !== false) return;
    setNotice({ severity: 'success', text: 'Grid is completely stopped: orders are canceled, positions are closed and the result is confirmed.' });
    setStopCommand(null); setBusy('');
  }, [data?.running, stopCommand]);

  const set = (key, value) => { setDraft((current) => ({ ...current, [key]: value })); setQuote(null); };
  const setSymbol = (symbol, key, value) => setDraft((current) => ({ ...current, symbols: current.symbols.map((row) => row.symbol === symbol ? { ...row, [key]: value } : row) }));
  const selected = draft?.symbols.filter((row) => row.enabled).map((row) => row.symbol) || [];
  const options = useMemo(() => Array.from(new Set([...marketOptions, ...(draft?.symbols || []).map((row) => row.symbol)])), [draft]);
  useEffect(() => {
    if (!symbolCommand) return undefined;
    let active = true;
    let timer;
    const poll = async () => {
      try {
        // Demo RESTART is recovered by its original UUID like KEEP/STOP.
        const restartRecovery = symbolCommand.kind === 'RESTART' && Boolean(symbolCommand.requestId);
        const command = symbolCommand.requestId
          ? await (restartRecovery ? api.getMultiGridRestartRequest : symbolCommand.kind === 'STOP' ? api.getMultiGridStopSymbolRequest : api.getMultiGridKeepRequest)(symbolCommand.requestId)
          : await api.getMultiGridCommand(symbolCommand.commandId);
        if (!active) return;
        if (symbolCommand.requestId) {
          if (command.runId !== symbolCommand.runId || command.symbol !== symbolCommand.symbol || !command.commandId
            || (symbolCommand.commandId && command.commandId !== symbolCommand.commandId)
            || (restartRecovery && command.action !== 'RESTART_SYMBOL')) throw new Error('The original command is unconfirmed.');
          saveSymbolActionRequest(markRestartAccepted({ ...symbolCommand, commandId: command.commandId }));
        }
        const snapshot = command.status === 'DONE' ? await loadGrid(false) : null;
        if (!active) return;
        // The generic generation fence stays for KEEP/STOP; RESTART uses its own successor fence.
        const contextChanged = !restartRecovery && symbolCommand.requestId && snapshot &&
          (snapshot.state?.run?.id !== symbolCommand.runId ||
            snapshot.state?.symbols?.find(row => row.symbol === symbolCommand.symbol)?.cycle_generation !== symbolCommand.cycleGeneration);
        const originalStopFinished = symbolCommand.kind === 'STOP' && symbolCommand.requestId && command.status === 'DONE'
          && ['STOPPED', 'STOPPED_BY_SL'].includes(command.symbolStatus) && command.cycleGeneration === symbolCommand.cycleGeneration;
        const result = restartRecovery ? gridRestartRecoveryResult(symbolCommand, command, snapshot)
          : originalStopFinished ? { done: true } : contextChanged ? { done: true, error: 'The original command has finished; the current Grid or cycle has changed. Check its state separately.' }
          : gridSymbolCommandResult(symbolCommand, command, snapshot);
        if (!result.done && result.notice) setNotice(result.notice);
        if (result.done) {
          await refreshPositionData();
          if (!active) return;
          setNotice({ severity: result.error ? 'error' : 'success', text: result.error || symbolCommand.successText });
          if (symbolCommand.requestId) { clearSymbolActionRequest(symbolCommand); keepSubmitRef.current = null; }
          setSymbolCommand(null); setBusy('');
          return;
        }
        timer = window.setTimeout(poll, 1000);
      } catch (error) {
        if (!active) return;
        setNotice({ severity: 'warning', text: symbolCommand.requestId ? symbolActionRecoveryNotice(symbolCommand.kind) : `The action is in progress; result verification is temporarily unavailable: ${error.message}` });
        timer = window.setTimeout(poll, 2000);
      }
    };
    poll();
    return () => { active = false; window.clearTimeout(timer); };
  }, [symbolCommand, loadGrid, refreshPositionData, api]);
  const action = async (name, fn) => {
    setBusy(name); setNotice(null);
    try {
      const response = await fn();
      if (name === 'calculate') setQuote(response);
      if (name === 'save') setDraft((current) => explicitGridDraft(response.config, current?.geometryMode));
      if (name === 'start') {
        for (const row of gridRequestConfig(draft).symbols || []) notifyCoinStarted(accountId, row.symbol, response.commandId || response.runId);
        setQuote(null);
        setCreationOpen(false);
        setConfirmation(null);
      }

      setNotice({ severity: 'success', text: name === 'start' ? 'The start command has been accepted by Grid-worker.' : name === 'save' ? 'The settings are saved.' : name === 'calculate' ? 'The calculation has been updated.' : 'The command has been accepted.' });
      await load(false);
    }
    catch (error) { setNotice({ severity: 'error', text: error.message }); }
    finally { setBusy(''); }
  };
  const stopAll = async (confirmedRunId, confirmedTargets) => {
    if (tradingMode === 'DEMO' && stopSubmitRef.current) return;
    setBusy('stop-all'); setNotice(null);
    let recovery;
    try {
      if (tradingMode === 'DEMO') {
        recovery = { accountId, runId: confirmedRunId, requestId: window.crypto.randomUUID(), targets: confirmedTargets, action: 'STOP_ALL' };
        if (!saveStopRequest(recovery)) throw new Error('Unable to save the command identifier. Allow tab storage and confirm again.');
        stopSubmitRef.current = recovery;
      }
      const result = await api.stopMultiGrid(recovery ? { requestId: recovery.requestId, runId: recovery.runId, targets: recovery.targets } : undefined);
      if (recovery && !result.commandId) throw new Error('No command number received. Checking the original operation.');
      const accepted = { ...recovery, commandId: result.commandId, commandDone: false };
      if (recovery) saveStopRequest(accepted);
      setStopCommand(accepted);
      setNotice({ severity: 'info', text: 'Stopping the Grid... Buttons will remain unavailable until confirmed completion.' });
      await load(false);
    } catch (error) {
      if (recovery && stopSubmitRef.current && (error.status == null || error.status >= 500 || error.status === 408)) {
        setStopCommand(recovery);
        setNotice({ severity: 'warning', text: 'The response is unconfirmed. Checking the original stop command; no duplicate command is sent.' });
        return;
      }
      if (recovery) { clearStopRequest(recovery); stopSubmitRef.current = null; }
      setStopCommand(null); setNotice({ severity: 'error', text: error.message }); setBusy('');
    }
  };
  const openSymbolAction = (kind, row) => setSymbolAction({ kind, symbol: row.symbol,
    ...(['KEEP', 'STOP', 'RESTART'].includes(kind) && tradingMode === 'DEMO' ? { confirmedRunId: run?.id, cycleGeneration: row.cycle_generation, policyRevision: row.cycle_policy_revision } : {}),
    // the original cycle is captured with the dialog, never taken from later data.
    ...(kind === 'RESTART' && tradingMode === 'DEMO' ? { cycleNumber: Number(row.cycle_number) } : {}),
  });
  const confirmSymbolAction = () => {
    if (!symbolAction || (['KEEP', 'STOP', 'RESTART'].includes(symbolAction.kind) && tradingMode === 'DEMO' && keepSubmitRef.current)) return;
    if (symbolAction.kind === 'KEEP' && tradingMode === 'DEMO' && (keepConfirmationReason ||
        symbolPositionState(runSymbols.find(row => row.symbol === symbolAction.symbol)) !== 'OPEN')) return;
    if (symbolAction.kind === 'STOP' && gridStopPositionReason(tradingMode, symbolPositionState(runSymbols.find(row => row.symbol === symbolAction.symbol)), data?.state?.run, { stateError: gridError })) return;
    const { kind, symbol } = symbolAction;
    let recovery = null;
    if (['KEEP', 'STOP', 'RESTART'].includes(kind) && tradingMode === 'DEMO') {
      recovery = { accountId, runId: symbolAction.confirmedRunId, cycleGeneration: symbolAction.cycleGeneration, policyRevision: symbolAction.policyRevision,
        requestId: window.crypto.randomUUID(), symbol, kind,
        ...(kind === 'RESTART' ? { cycleNumber: symbolAction.cycleNumber } : {}),
        successText: kind === 'KEEP' ? `${symbol}: grid orders canceled, position retained.` : kind === 'STOP' ? `${symbol}: Grid has stopped, orders have been canceled.` : `${symbol}: New grid started.` };
      if (kind === 'RESTART' && !restartRequestValid(recovery)) {
        setNotice({ severity: 'error', text: 'Refresh the restart confirmation: the original Grid, cycle and revision are not confirmed.' }); return;
      }
      if (!saveSymbolActionRequest(recovery)) {
        setNotice({ severity: 'error', text: 'Unable to save the command identifier. Allow tab storage and confirm again.' }); return;
      }
      keepSubmitRef.current = recovery;
      setSymbolCommand(recovery);
    }
    setSymbolAction(null);
    setBusy(`${kind.toLowerCase()}-${symbol}`);
    const text = kind === 'KEEP' ? 'We cancel the grid orders and leave the position...' : kind === 'STOP' ? 'We cancel orders and stop Grid...' : 'Restarting the grid...';
    setNotice({ severity: 'info', text: `${symbol}: ${text}` });
    const send = kind === 'KEEP' ? api.keepMultiGridPosition : kind === 'STOP' ? api.stopMultiGridSymbol : api.restartMultiGridSymbol;
    // Demo KEEP/STOP: a late POST outcome may mutate UI/storage only while this request still owns the
    // active operation guard. Once status recovery finished it (guard cleared) or a newer operation
    // replaced it, the late response is ignored. It is also ignored once this GridWorkspace instance
    // unmounted (account switch / remount): its requestId-only ref stays valid there, so liveness is
    // checked too. Demo RESTART uses the same fence. Legacy Live (no recovery) is unchanged.
    const ownsOperation = () => !recovery || (workspaceMountedRef.current && keepSubmitRef.current?.requestId === recovery.requestId);
    send(symbol, recovery ? { requestId: recovery.requestId, runId: recovery.runId, cycleGeneration: recovery.cycleGeneration, policyRevision: recovery.policyRevision } : undefined).then((response) => {
      if (!ownsOperation()) return;
      if (kind === 'RESTART' && !recovery) notifyCoinStarted(accountId, symbol, response.commandId);
      if (!response.commandId) throw new Error("No command ID was received. Check the coin's status before retrying.");
      const accepted = recovery ? markRestartAccepted({ ...recovery, commandId: response.commandId }) : null;
      if (recovery) saveSymbolActionRequest(accepted);
      setSymbolCommand({ ...accepted, commandId: response.commandId, symbol, kind,
        cycleNumber: recovery?.cycleNumber ?? data?.state?.symbols?.find((row) => row.symbol === symbol)?.cycle_number ?? 0,
        successText: kind === 'KEEP' ? `${symbol}: grid orders canceled, position retained.` : kind === 'STOP' ? `${symbol}: Grid has stopped, orders have been canceled.` : `${symbol}: New grid started.`,
      });
    }).catch((error) => {
      if (!ownsOperation()) return;
      if (recovery && (error.status == null || error.status >= 500 || error.status === 408)) {
        setNotice({ severity: 'warning', text: symbolActionRecoveryNotice(recovery.kind) }); return;
      }
      if (recovery) { clearSymbolActionRequest(recovery); keepSubmitRef.current = null; setSymbolCommand(null); }
      setNotice({ severity: 'error', text: error.message }); setBusy('');
    });
  };
  // start reminder on Demo RESTART acceptance (not a trade
  // confirmation). Acceptance may be learned from the POST response or from the original-UUID
  // status read after an uncertain response; emit once per original request. KEEP/STOP and
  // records without a command ID are returned unchanged.
  const markRestartAccepted = (op) => {
    if (op?.kind !== 'RESTART' || !op.requestId || !op.commandId) return op;
    const stored = readRestartRequest(op.accountId);
    const notified = op.startNotified || restartNotifiedRef.current.has(op.requestId)
      || (stored?.requestId === op.requestId && stored.startNotified === true);
    restartNotifiedRef.current.add(op.requestId);
    if (!notified) notifyCoinStarted(op.accountId, op.symbol, op.commandId);
    return { ...op, startNotified: true };
  };
  const changeCyclePolicy = async (symbol, stopAfterCycle, confirmedContext) => {
    const scope = symbol || 'all coins';
    const busyKey = `cycle-policy-${symbol || 'all'}`;
    setBusy(busyKey); setNotice(null);
    let recovery = null;
    try {
      const successText = stopAfterCycle
          ? `${symbol || 'All coins'}: The current cycle will be the last. orders and positions have not been changed.`
          : `${symbol || 'All coins'}: Automatic new cycles are allowed again.`;
      if (tradingMode === 'DEMO') {
        if (!confirmedContext || confirmedContext.runId !== data?.state?.run?.id) throw new Error('The Grid session has changed. Refresh the confirmation.');
        const prepared = { accountId, ...confirmedContext, requestId: crypto.randomUUID(), symbol: symbol || null, stopAfterCycle, successText };
        if (!saveCycleRequest(prepared)) throw new Error('Unable to save the command identifier. Allow tab storage and confirm again.');
        recovery = prepared;
        setCycleCommand(recovery);
      }
      const result = await api.setMultiGridCyclePolicy(symbol, stopAfterCycle,
        recovery ? { requestId: recovery.requestId, runId: recovery.runId, targets: recovery.targets } : {});
      if (!result.commandId) throw new Error('No command number received. Checking the original operation.');
      const accepted = { ...recovery, commandId: result.commandId, successText };
      if (recovery) saveCycleRequest(accepted);
      setCycleCommand(accepted);
      setNotice({ severity: 'info', text: 'Saving the cycle mode…' });
    } catch (error) {
      if (recovery && (error.status == null || error.status >= 500 || error.status === 408)) {
        // A missing response cannot prove rejection. Recover by the identity
        // saved before sending; never create a fresh write to discover its ID.
        setCycleCommand(recovery);
        setNotice({ severity: 'warning', text: 'The response is unconfirmed. Checking the original cycle command; no duplicate command is sent.' });
        return;
      }
      if (recovery) { clearCycleRequest(recovery); setCycleCommand(null); }
      setNotice({ severity: 'error', text: error.message });
      setBusy('');
    }
  };
  // Demo only: shared controller of original auto-margin SETTING saves (protection window and
  // Lifebuoy). Stored originals are restored and read read-only on (re)mount; nothing is resent.
  // `loadGrid` resolves to the accepted fresh state (null when it failed or a newer load superseded it);
  // a "current setting" success is claimed only from that returned state in an unchanged view.
  // Demo only: the shared CURRENT row of this workspace instance for a coin (null after an
  // account/mode switch unmounted this instance, or when the run/coin is no longer shown). Read-only getter for
  // GridAutomationControls' latest admission re-check; it sends nothing and changes no state.
  const latestAutomationRow = (row) => (workspaceMountedRef.current ? latestGridSymbolRow(gridDataRef.current, row) : null);
  const autoMarginRequests = useGridAutoMarginRequests({ api, accountId, tradingMode, refresh: loadGrid, onNotice: setNotice });
  const autoMarginRequestFor = (symbol) => (tradingMode === 'DEMO' ? {
    blocked: autoMarginRequests.blocked(accountId, symbol),
    recovery: autoMarginRequests.view(accountId, symbol),
    check: () => autoMarginRequests.check(symbol),
    seal: () => autoMarginRequests.seal(symbol),
  } : null);
  // Demo only: same shared protocol for the downside ON/OFF + profit-buffer setting (protection
  // window). Own per-account+coin originals; no global busy; restored/read read-only on (re)mount.
  const downsideRequests = useGridDownsideRequests({ api, accountId, tradingMode, refresh: loadGrid, onNotice: setNotice });
  const downsideRequestFor = (symbol) => (tradingMode === 'DEMO' ? {
    blocked: downsideRequests.blocked(accountId, symbol),
    recovery: downsideRequests.view(accountId, symbol),
    check: () => downsideRequests.check(symbol),
    seal: () => downsideRequests.seal(symbol),
  } : null);
  // Demo only: same shared protocol for the BUY-streak limit setting (protection window). Own
  // per-account+coin originals; no global busy; restored/read read-only on (re)mount; never resent.
  const buyStreakRequests = useGridBuyStreakRequests({ api, accountId, tradingMode, refresh: loadGrid, onNotice: setNotice });
  const buyStreakRequestFor = (symbol) => (tradingMode === 'DEMO' ? {
    blocked: buyStreakRequests.blocked(accountId, symbol),
    recovery: buyStreakRequests.view(accountId, symbol),
    check: () => buyStreakRequests.check(symbol),
    seal: () => buyStreakRequests.seal(symbol),
    save: (row, limit) => changeBuyStreakPolicy(row, limit),
  } : null);
  const changeBuyStreakPolicy = async (row, limit) => {
    // Demo only: re-checks THIS workspace instance (an unmounted instance after an account/mode switch
    // never sends) and the LATEST state row of this run/coin: readiness fact, RUNNING, same cycle
    // generation and BUY-streak revision as the row the user acted on. A refusal sends nothing and sets no busy.
    // Then the intent is stored BEFORE the PUT with its own UUID and resolved only by the exact proof of that
    // original (PUT echo, read-only lookup or explicit seal). Returns, ONLY when the controller proved the exact
    // original AND the fresh state returned by its refresh shows it as current (revision = base + 1, same limit),
    // that verified state in the legacy shape; otherwise false (proved not saved) / null (unresolved, history,
    // superseded or not confirmed). Live never reaches this handler (the control saves directly there).
    if (tradingMode !== 'DEMO') return false;
    const latest = workspaceMountedRef.current ? latestGridSymbolRow(gridDataRef.current, row) : null;
    const blockedReason = gridBuyStreakBlockedReason(tradingMode, latest)
      || (latest.status !== 'RUNNING' || String(latest.cycle_generation ?? '') !== String(row?.cycle_generation ?? '')
        || String(latest.buy_streak_revision ?? '') !== String(row?.buy_streak_revision ?? '') ? GRID_BUY_STREAK_FACT_MISSING : '');
    if (blockedReason) {
      setNotice({ severity: 'warning', text: `${row?.symbol}: ${blockedReason}` });
      return false;
    }
    const result = await buyStreakRequests.submit(row, limit);
    return result === true ? { ok: true, buy_streak_limit: limit, buy_streak_revision: row.buy_streak_revision + 1 } : result;
  };
  // Demo only: an EXACT server-confirmed automation setting (control/value + revision base+1 for
  // this account/run/coin/generation) is applied to the LATEST row of this workspace instance at once, so the
  // ordinary BUY/SELL price pencils follow the accepted policy before the next state read. Older in-flight
  // state reads are invalidated (grid read epoch only); no request, status or native fact is fabricated.
  const confirmAutomation = (operation) => confirmGridAutomationForWorkspace({ tradingMode, accountId,
    mountedRef: workspaceMountedRef, dataRef: gridDataRef, requestIdRef, setData }, operation);
  const changeAutoMarginPolicy = async (row, enabled) => {
    // Demo only: shared guard for every caller (protection window and Lifebuoy). Re-checks the
    // LATEST state row of this run/coin; a pending command, STOP_ALL or non-admissible status refuses
    // without any request. No automatic retry: after the state clears, only a new explicit save is sent.
    // Live: reason is always '' (legacy). The backend admission stays authoritative (read can race).
    const blockedReason = gridAutoMarginBlockedReason(tradingMode, latestGridSymbolRow(gridDataRef.current, row));
    if (blockedReason) {
      setNotice({ severity: 'warning', text: `${row.symbol}: ${blockedReason}` });
      return false;
    }
    // Demo only: the intent is stored BEFORE the PUT with its own UUID and resolved only by the
    // exact proof of that original (PUT echo, read-only lookup or explicit seal). An unresolved original
    // blocks only this coin's auto-margin setting on this account; it holds no global busy state, so other
    // coins/accounts and emergency stop/close stay available. Returns true / false / null (unresolved).
    if (tradingMode === 'DEMO') return autoMarginRequests.submit(row, enabled);
    setBusy(`auto-margin-${row.symbol}`);
    try {
      await api.setMultiGridAutoMarginPolicy(row.symbol, enabled, row.cycle_generation, row.auto_margin_revision);
      await loadGrid();
      setNotice({ severity: 'success', text: `${row.symbol}: auto margin top-up ${enabled ? 'enabled' : 'off'}.` });
      return true;
    } catch (error) { setNotice({ severity: 'error', text: error.message }); return false; }
    finally { setBusy(''); }
  };
  const changeDownsidePolicy = async (row, enabled, rawBuffer) => {
    // Demo only: shared guard for every caller. Re-checks THIS workspace instance (account/mode:
    // an unmounted instance after an account/mode switch never sends) and the LATEST state row of this
    // run/coin: server availability fact, RUNNING, same cycle generation and downside revision as the row
    // the user acted on. A refusal sends nothing and sets no busy state; after the state clears only a new
    // explicit save is sent (no automatic retry). Live: legacy, no fact dependency. Backend stays authoritative.
    if (tradingMode === 'DEMO') {
      const latest = workspaceMountedRef.current ? latestGridSymbolRow(gridDataRef.current, row) : null;
      const blockedReason = gridDownsideBlockedReason(tradingMode, latest, row);
      if (blockedReason) {
        setNotice({ severity: 'warning', text: `${row.symbol}: ${blockedReason}` });
        return;
      }
      // Demo only: exact buffer TEXT (one decimal comma normalised to a dot, existing 0..100 range,
      // no Number/rounding). The intent is stored BEFORE the PUT with its own UUID and resolved only by the
      // exact proof of that original (PUT echo, read-only lookup or explicit seal). An unresolved original
      // blocks only this coin's downside setting on this account; no global busy, so stop/close, other coins
      // and other settings stay available. Returns true / false / null (unresolved or not current).
      const exactBuffer = downsideBufferText(String(rawBuffer ?? ''));
      if (exactBuffer == null) {
        setNotice({ severity: 'error', text: DOWNSIDE_BUFFER_INVALID });
        return;
      }
      return downsideRequests.submit(row, enabled, exactBuffer);
    }
    const buffer = Number(rawBuffer);
    if (String(rawBuffer).trim() === '' || !Number.isFinite(buffer) || buffer < 0 || buffer > 100) {
      setNotice({ severity: 'error', text: 'Enter a profit buffer from 0 to 100% of the budget.' });
      return;
    }
    setBusy(`downside-${row.symbol}`);
    try {
      await api.setMultiGridDownsidePolicy(row.symbol, enabled, buffer, row.cycle_generation, row.downside_protection_revision);
      await loadGrid();
      setNotice({ severity: 'success', text: `${row.symbol}: ${enabled ? 'enabled' : 'off'} protection.` });
    } catch (error) { setNotice({ severity: 'error', text: error.message }); }
    finally { setBusy(''); }
  };
  const changeBuyPolicy = async (symbol, buyPaused, cycleGeneration, policyRevision) => {
    // Cancellation can wait on the exchange. Never lock explicit STOP/KEEP
    // or unrelated symbols behind that wait.
    if (tradingMode === 'DEMO') {
      if (buyCommandsRef.current[symbol]) return;
      const operation = { accountId, requestId: crypto.randomUUID(), runId: run.id, symbol, buyPaused,
        cycleGeneration, policyRevision, successText: buyPaused
          ? `${symbol}: Grid BUY cancellation confirmed. SELL and TP/SL continue to work.`
          : `${symbol}: BUY is allowed at the same levels, without buying on the market.` };
      if (!saveBuyRequest(operation)) {
        setNotice({ severity: 'error', text: 'Could not save the original BUY command. The request was not sent.' }); return;
      }
      updateBuyCommand(operation);
      setNotice({ severity: 'info', text: buyRequestNotice });
      try {
        const result = await api.setMultiGridBuyPolicy(symbol, buyPaused, cycleGeneration, policyRevision);
        if (buyCommandsRef.current[symbol]?.requestId === operation.requestId) {
          updateBuyCommand({ ...operation, commandId: result.commandId });
        }
      } catch (error) {
        if (buyCommandsRef.current[symbol]?.requestId !== operation.requestId) return;
        if (error.status === 409) {
          // A transport can replay PUT after losing the accepted response.
          // A stale-proof rejection does not prove that the original failed.
          try {
            const command = await api.getMultiGridBuyRequest(operation);
            if (buyCommandsRef.current[symbol]?.requestId !== operation.requestId) return;
            if (command.symbol !== symbol || !Number.isSafeInteger(command.commandId) || command.commandId <= 0) {
              throw new Error(buyRequestNotice);
            }
            updateBuyCommand({ ...operation, commandId: command.commandId });
            setNotice({ severity: 'info', text: buyRequestNotice });
          } catch (lookupError) {
            if (buyCommandsRef.current[symbol]?.requestId !== operation.requestId) return;
            if (lookupError.status === 404) {
              updateBuyCommand(operation, true); setNotice({ severity: 'error', text: error.message });
            } else setNotice({ severity: 'warning', text: buyRequestNotice });
          }
        } else if ([400, 401, 403, 422].includes(error.status)) {
          updateBuyCommand(operation, true); setNotice({ severity: 'error', text: error.message });
        } else setNotice({ severity: 'warning', text: buyRequestNotice });
      }
      return;
    }
    setNotice(null);
    try {
      const result = await api.setMultiGridBuyPolicy(symbol, buyPaused, cycleGeneration, policyRevision);
      setCycleCommand({ commandId: result.commandId, buySymbol: symbol, successText: buyPaused
        ? `${symbol}: Grid BUY cancellation confirmed. SELL and TP/SL continue to work.`
        : `${symbol}: BUY is allowed at the same levels, without buying on the market.` });
      setNotice({ severity: 'info', text: buyPaused ? 'Checking the cancellation of BUY on the exchange...' : 'Resuming BUY…' });
    } catch (error) {
      setNotice({ severity: 'error', text: error.message }); setBusy('');
    }
  };
  // Demo only: same shared protocol for BOTH automation switches (shift / extra_sell): one original
  // per account + coin, stored before the PUT, restored/read read-only on (re)mount, never resent except the
  // existing busy-only retry of the SAME original. An exact still-current APPLIED receipt is projected at once into
  // the authoritative row through the unchanged helper (pencils follow the accepted policy while the
  // post-proof Grid read is still pending); that helper re-checks account/run/generation/base/result revision and
  // never overwrites a newer value or another context. "Saved" stays the controller's fresh-current verification.
  const automationRequests = useGridAutomationRequests({ api, accountId, tradingMode, refresh: loadGrid, onNotice: setNotice,
    onReceipt: (op, step) => confirmAutomation({ accountId: op.accountId, runId: op.runId, symbol: op.symbol,
      cycleGeneration: op.cycleGeneration, baseRevision: op.policyRevision, control: op.control, enabled: op.enabled,
      result: { automation_controls: step.appliedControls, automation_revision: step.appliedRevision } }) });
  const automationRequestFor = (symbol) => (tradingMode === 'DEMO' ? {
    blocked: automationRequests.blocked(accountId, symbol),
    recovery: automationRequests.view(accountId, symbol),
    check: () => automationRequests.check(symbol),
    seal: () => automationRequests.seal(symbol),
    save: (row, control, enabled, options) => changeAutomationSetting(row, control, enabled, options),
  } : null);
  const changeAutomationSetting = async (row, control, enabled, { active } = {}) => {
    // Demo only: re-checks THIS workspace instance (an unmounted instance after an account/mode switch
    // never sends) and the LATEST row of this run/coin with the rule (server fact, RUNNING, loaded strict
    // controls, shift-only SOURCE_PAIRS, same generation + automation revision as the row the user acted on). A
    // refusal sends nothing. The same check joins the child's latest predicate before every busy-only retry.
    if (tradingMode !== 'DEMO' || typeof active !== 'function') return false;
    const latestReason = () => gridAutomationBlockedReason(tradingMode,
      workspaceMountedRef.current ? latestGridSymbolRow(gridDataRef.current, row) : null, { reviewed: row, control });
    const blockedReason = latestReason();
    if (blockedReason) {
      setNotice({ severity: 'warning', text: `${row?.symbol}: ${blockedReason}` });
      return false;
    }
    return automationRequests.submit(row, control, enabled, { active: () => active() === true && !latestReason() });
  };
  const requestCyclePolicy = (symbol, stopAfterCycle) => {
    let confirmedContext;
    if (tradingMode === 'DEMO') {
      try { confirmedContext = captureCycleContext(data, symbol); }
      catch (error) { setNotice({ severity: 'error', text: error.message }); return; }
    }
    setConfirmation({
    type: 'CYCLE_POLICY',
    confirmedContext,
    symbol,
    stopAfterCycle,
    title: stopAfterCycle ? 'End after current cycle' : 'Continue automatic cycles',
    description: stopAfterCycle
      ? `${symbol || 'All current cycles'} will continue to work without canceling orders and closing positions, but a new entry will not be created after completion.`
      : `${symbol || 'all coins'} will again allow automatic new cycles.`,
    details: [stopAfterCycle
      ? 'Current orders, position and its TP/SL will not change.'
      : 'The new cycle will be able to create a fresh Market entry after the current one is completed normally.'],
    confirmLabel: stopAfterCycle ? 'End after cycle' : 'Continue cycles',
    confirmColor: stopAfterCycle ? 'warning' : 'success',
    });
  };
  const requestStopAll = () => {
    let context;
    if (tradingMode === 'DEMO') {
      try { context = captureStopContext(data); }
      catch (error) { setNotice({ severity: 'error', text: error.message }); return; }
    }
    setConfirmation({ type: 'STOP_ALL', confirmedRunId: context?.runId, confirmedTargets: context?.targets, title: 'Stop the entire Grid session', description: 'All active Grid orders will be canceled, and open positions will be closed with reduce-only Market orders.', details: ['The actual price and outcome will be determined after execution on the exchange.', 'CoinHelm keeps the controls locked until the worker confirms completion.'], confirmLabel: 'Stop and close', confirmColor: 'error' });
  };
  const confirmWorkspaceAction = () => {
    const pending = confirmation;
    if (!pending) return;
    if (pending.type === 'STOP_ALL' && stopConfirmationReason) return;
    if (pending.type === 'CYCLE_POLICY' && cycleConfirmationReason) return;
    if (pending.type === 'BUY_POLICY' && buyConfirmationReason) return;
    if (pending.type !== 'START') setConfirmation(null);
    if (pending.type === 'STOP_ALL') stopAll(pending.confirmedRunId, pending.confirmedTargets);
    if (pending.type === 'START') action('start', () => api.startMultiGrid(gridRequestConfig(draft)));
    if (pending.type === 'ADD_SYMBOLS') submitAddition(pending.config);
    if (pending.type === 'CYCLE_POLICY') changeCyclePolicy(pending.symbol, pending.stopAfterCycle, pending.confirmedContext);
    if (pending.type === 'BUY_POLICY') changeBuyPolicy(pending.symbol, pending.buyPaused, pending.cycleGeneration, pending.policyRevision);
  };
  const openCreation = async (type = 'LONG') => {
    setGridType(type);
    setCreationOpen(true);
    if (!data?.running) return;
    const next = {...draft,symbols:[]};
    addDraftRef.current=next; setAddDraft(next); setAddQuote(null); setAddError(''); setAddAvailability([]);
    try { const result=await api.getGridAdditionAvailability(); setAddAvailability(result.conflicts || []); }
    catch(error) { setAddError(error.message); }
  };
  const applyMarketStudy = async (study) => {
    if (study.exchangeAccountId !== accountId || study.tradingMode !== tradingMode) {
      throw new Error('The calculation applies to a different account. Perform a new calculation.');
    }
    const next = applyMarketStudyToDraft(draft, study);
    if (data.running) {
      const availability = await api.getGridAdditionAvailability();
      if ((availability.conflicts || []).some(row => row.symbol === study.symbol)) {
        throw new Error(`${study.symbol} is already used by Grid or Calculator. The existing grid was not changed.`);
      }
      addDraftRef.current = next; setAddDraft(next); setAddQuote(null); setAddError('');
      setAddAvailability(availability.conflicts || []);
    } else {
      setDraft(next); setQuote(null);
    }
    setGridType('LONG');
    setCreationOpen(true);
    setNotice({ severity: 'info', text: `Only ${study.symbol} is selected in the form: width, cells, NET, margin and leverage are set. TP/SL saved; check them and perform a fresh Calculator calculation.` });
  };
  const calculateAddition = async () => {
    const config=gridRequestConfig(addDraftRef.current);
    const fingerprint=JSON.stringify(config);
    setBusy('calculate-additions'); setAddError(''); setAddQuote(null);
    try { const result=await api.calculateGridAdditions(config); if (JSON.stringify(gridRequestConfig(addDraftRef.current))===fingerprint) setAddQuote(result); }
    catch(error) { setAddError(error.message); }
    finally { setBusy(''); }
  };
  const submitAddition = async (config) => {
    setBusy('add-symbols'); setAddError('');
    try {
      const result=await api.addGridSymbols(config);
      for (const symbol of result.symbols || []) notifyCoinStarted(accountId, symbol, result.runId);
      setAdditionPending({symbols:result.symbols,runId:result.runId,minimumSnapshotRequestId:requestIdRef.current.grid + 1}); setCreationOpen(false);
      setNotice({severity:'info',text:`Adding coins: ${result.symbols.join(', ')}. Awaiting startup…`});
      await load(false);
    } catch(error) { setAddError(error.message); setBusy(''); }
  };
  useEffect(() => {
    const result = gridAdditionResult(additionPending, data);
    if (!result.done) return;
    if (result.sessionChanged) {
      setNotice({severity:'warning',text:'The session has ended or changed. The result of the addition is available in the Grid history.'});
      setAdditionPending(null); setBusy(''); return;
    }
    const failures = result.failures;
    setNotice({severity:failures.length ? 'error' : 'success',text:failures.length ? failures.map(row => `${row.symbol}: ${row.error_text || row.status}`).join('; ') : `Coins added and launched: ${additionPending.symbols.join(', ')}.`});
    setAdditionPending(null); setBusy('');
  }, [additionPending,data]);
  const running = Boolean(data?.running);
  const neutralPanel = <NeutralGridPanel exchange={exchange} tradingMode={tradingMode}
    showSetup={creationOpen && gridType !== 'LONG'} setupType={gridType === 'SHORT' ? 'SHORT' : 'NEUTRAL'} setupContainer={neutralSetupContainer}
    options={options}
    onShowSetup={openCreation} onSetupBusy={setNeutralSetupBusy}
    onStartAccepted={() => setCreationOpen(false)}
    showSessionType={running} sessionDisabled={operationLocked} onStateChange={setNeutralState} />;
  if (!draft || !data) {
    if (gridLoading) return <Stack spacing={2.5}>{neutralPanel}<GridWorkspaceSkeleton /></Stack>;
    return <Stack spacing={2}>{neutralPanel}
      <Alert severity="warning">{gridError || 'Failed to load Grid state.'}</Alert>
      <Button variant="outlined" onClick={() => loadGrid(true)} sx={{ alignSelf: 'flex-start' }}>Retry</Button>
    </Stack>;
  }
  const run = data.state?.run;
  const workingEconomicsByCycle = new Map(workingGridEconomics.map((row) => [
    `${row.run_id}:${row.symbol}:${row.cycle_number}`, row,
  ]));
  const runSymbols = (data.state?.symbols || []).map((row) => ({
    ...row,
    ...(workingEconomicsByCycle.get(`${row.run_id}:${row.symbol}:${row.cycle_number}`) || {}),
    ...(workingEconomicsRefreshing(row,
      workingEconomicsByCycle.get(`${row.run_id}:${row.symbol}:${row.cycle_number}`))
      ? (exchange === 'BINANCE' ? { market_pnl_status: 'REFRESHING' } : { pnl_breakdown_status: 'REFRESHING' }) : {}),
    accounting: pairEconomics.find((item) => gridEconomicsKey(item) === gridEconomicsKey(row))?.accounting,
    lifebuoyTotals: pairTotals(scopedPairs(lifebuoyHistory.rows, [accountId], { runId: row.run_id, symbol: row.symbol, cycleNumber: row.cycle_number }).filter(pair => String(pair.cycleGeneration) === String(row.cycle_generation))),
    lifebuoyHistoryUnavailable: lifebuoyHistory.loading || lifebuoyHistory.errors.length > 0,
  }));
  const positionsReady = positionsSnapshotAvailable && !positionsLoading && !positionsError;
  const symbolPositionState = (row) => {
    if (!row || !positionsReady || isTerminalGridStatus(row.status)) return 'UNKNOWN';
    const position = gridPositionForSymbol(row, positions);
    if (position) return gridPositionState(position.size);
    return positions.some((item) => item.symbol === row.symbol) ? 'UNKNOWN' : 'FLAT';
  };
  const visibleRunSymbols = visibleWorkingGridSymbols({
    rows: runSymbols,
    positions,
    openOrders: exchangeOrders,
    positionsSnapshotAvailable: positionsReady,
    ordersSnapshotAvailable: !ordersLoading && !ordersError && exchangeSnapshotAvailable,
  });
  const sessionStopping = Boolean(stopCommand) || run?.status === 'STOPPING' || Boolean(run?.stop_requested);
  const sessionControlsDisabled = operationLocked || Boolean(busy) || Boolean(symbolCommand) || Boolean(additionPending) || sessionStopping;
  // only the global operation lock may be bypassed, only on Demo, only for the row's own pending
  // PARTIAL_CLOSE, and only into the recovery-only modal. Local busy/command/addition/stop, Grid state error and
  // unknown position state keep the old disabled behavior.
  const partialCloseRecoveryFor = (row) => tradingMode === 'DEMO' && operationLocked
    && !busy && !symbolCommand && !additionPending && !sessionStopping && !gridError
    && positionsReady && symbolPositionState(row) !== 'UNKNOWN'
    && gridOwnPartialCloseRecoveryAllowed(operations, { accountId, tradingMode, symbol: row.symbol });
  const stopConfirmationReason = confirmation?.type === 'STOP_ALL' ? gridStopConfirmationReason({
    tradingMode, confirmedRunId: confirmation.confirmedRunId, confirmedTargets: confirmation.confirmedTargets, data, blocked: sessionControlsDisabled,
  }) : '';
  const cycleConfirmationReason = confirmation?.type === 'CYCLE_POLICY' ? gridCycleConfirmationReason({
    tradingMode, confirmation, data, blocked: sessionControlsDisabled,
  }) : '';
  const buyConfirmationReason = confirmation?.type === 'BUY_POLICY' ? gridBuyConfirmationReason({
    tradingMode, confirmation, data, blocked: sessionControlsDisabled || cycleCommand?.buySymbol === confirmation.symbol || Boolean(buyCommands[confirmation.symbol]),
  }) : '';
  const symbolStopPositionReason = symbolAction?.kind === 'STOP' ? gridStopPositionReason(tradingMode, symbolPositionState(runSymbols.find(row => row.symbol === symbolAction.symbol)), data?.state?.run, { stateError: gridError }) : '';
  const keepConfirmationReason = gridKeepConfirmationReason({
    tradingMode, confirmation: symbolAction, data, blocked: sessionControlsDisabled,
  });
  // Demo KEEP disclosure + navigation to the existing TP/SL editor. Live gets null props.
  const keepTargetRow = tradingMode === 'DEMO' && symbolAction?.kind === 'KEEP'
    ? runSymbols.find((row) => row.symbol === symbolAction.symbol) : undefined;
  const keepProtection = keepTargetRow && positionsReady
    ? gridKeepProtectionDisclosure(keepTargetRow, gridPositionForSymbol(keepTargetRow, positions), formatPositionPrice) : null;
  const keepProtectionEditReason = gridKeepProtectionEditReason({
    tradingMode, confirmation: symbolAction, keepConfirmationReason, stateError: gridError,
    positionsUnconfirmed: !positionsReady, positionState: symbolPositionState(keepTargetRow),
    targetVisible: Boolean(keepTargetRow) && visibleRunSymbols.some((row) => row.symbol === keepTargetRow.symbol),
  });
  keepReturnGateRef.current = { blocked: sessionControlsDisabled, otherOperationOpen: Boolean(symbolAction || confirmation || creationOpen) };
  // keep-protection handoff: begin
  const startKeepProtectionEdit = () => {
    if (keepProtectionEditRef.current) return;
    const handoff = gridKeepProtectionHandoff({ tradingMode, accountId, confirmation: symbolAction, reason: keepProtectionEditReason, id: keepProtectionSeqRef.current + 1 });
    if (!handoff) return;
    keepProtectionSeqRef.current = handoff.id; // monotonic: any older pending return is now stale
    keepProtectionEditRef.current = handoff;
    setSymbolAction(null); // the captured KEEP proof is dropped; nothing is submitted
    setKeepProtectionEdit(handoff);
  };
  const finishKeepProtectionEdit = async ({ id, outcome }) => {
    const handoff = keepProtectionEditRef.current;
    if (!handoff || handoff.id !== id) return;
    keepProtectionEditRef.current = null;
    setKeepProtectionEdit(null);
    if (!workspaceMountedRef.current || outcome === 'SUPERSEDED') return;
    if (outcome === 'UNMOUNTED') { setNotice({ severity: 'warning', text: `${handoff.symbol}: ${KEEP_PROTECTION_TARGET_GONE}` }); return; }
    if (outcome === 'UNAVAILABLE') setNotice({ severity: 'warning', text: `${handoff.symbol}: ${KEEP_PROTECTION_EDITOR_BUSY}` });
    const [grid, positionsResponse] = await Promise.all([loadGrid(false), loadPositions(false)]);
    // Fence: a newer handoff (even one that already finished) owns the UI; this late return is dropped.
    if (!workspaceMountedRef.current || keepProtectionEditRef.current || keepProtectionSeqRef.current !== handoff.id) return;
    const result = gridKeepProtectionReturn({ tradingMode, accountId, handoff, grid,
      positions: positionsResponse ? positionsResponse.positions || [] : null, gate: keepReturnGateRef.current });
    if (result.confirmation) setSymbolAction(result.confirmation);
    else if (result.reason) setNotice({ severity: 'warning', text: `${handoff.symbol}: the “Keep position” confirmation was not reopened. ${result.reason}` });
  };
  // keep-protection handoff: end
  const keepProtectionRequest = keepProtectionEdit ? { id: keepProtectionEdit.id, onFinish: finishKeepProtectionEdit } : null;
  const cyclingRows = cyclePolicyRows(runSymbols);
  const allStoppingAfterCycle = allCyclesMarkedToStop(runSymbols);
  const totalProfit = runSymbols.some((row) => row.grid_profit_confirmed === false)
    ? null
    : runSymbols.reduce((sum, row) => sum + Number(row.grid_profit_usdt || 0), 0);
  const workingMarketSymbols = runSymbols
    .filter((row) => !['STOPPED', 'STOPPED_BY_SL', 'ERROR'].includes(row.status))
    .map((row) => normalizeSymbol(row.symbol))
    .filter(Boolean);
  const gridMarketSymbols = Array.from(new Set(
    (workingMarketSymbols.length ? workingMarketSymbols : selected).map(normalizeSymbol).filter(Boolean),
  )).slice(0, MAX_COINS);
  const creationBusy = Boolean(busy) || neutralSetupBusy;
  const creationDraft = running ? addDraft : draft;
  const creationQuote = running ? addQuote : quote;
  const launchBlocked = tradingMode === 'DEMO' && !neutralState.loaded;

  return <Stack spacing={2.5} sx={{ minWidth: 0 }}>
    <FloatingNotice notice={notice} noticeKey={accountId} onClose={() => setNotice(null)} />
    <GridMarketStudyPanel draft={draft} options={options} running={running} disabled={sessionControlsDisabled} onApply={applyMarketStudy} heading={<GridTitle workerOnline={data.workerOnline} symbols={runSymbols} neutralRuns={neutralState.runs} />} marketAction={<>
      <Button variant="outlined" startIcon={<AddOutlinedIcon />} disabled={sessionControlsDisabled} onClick={() => openCreation()}>New grid</Button>
      <Button variant="outlined" startIcon={<ShowChartOutlinedIcon />} disabled={!gridMarketSymbols.length} aria-describedby={gridMarketSymbols.length ? undefined : 'grid-market-view-disabled-reason'} onClick={() => navigate('/market', { state: { marketSymbols: gridMarketSymbols, marketPeriod: '1h' } })}>View in Market</Button>
    </>} />
    {!gridMarketSymbols.length ? <Alert severity="info" id="grid-market-view-disabled-reason">To view in Market, you need active or selected Grid coins.</Alert> : null}
    {gridError ? <Alert severity="warning" action={<Button color="inherit" size="small" onClick={() => loadGrid(false)}>Retry</Button>}>The Grid state was temporarily not updated: {gridError}</Alert> : null}
    {liveBlocked ? <Alert severity="warning">The LIVE key can be verified and saved, but new LIVE entries are currently disabled on the server. Closing the position and its TP/SL remain available.</Alert> : null}
    {!data.workerOnline ? <Alert severity="warning">Calculation and saving are available. The actual launch is blocked until a separate Grid-worker is turned on by the operator.</Alert> : null}



    {neutralPanel}
    {running ? <>
        <GridSessionCard activeCount={visibleRunSymbols.filter((row) => !['STOPPED', 'STOPPED_BY_SL', 'ERROR'].includes(row.status)).length}
        scopeLabel="LONG Grid" disabled={sessionControlsDisabled} liveBlocked={liveBlocked} stopping={sessionStopping} hasCycles={Boolean(cyclingRows.length)} allStoppingAfterCycle={allStoppingAfterCycle} onAdd={openCreation} onCycle={() => requestCyclePolicy(null, !allStoppingAfterCycle)} onStop={requestStopAll}>
        {draft.sessionProfitProtectionEnabled ? <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(5,minmax(0,1fr))' }, gap: 1.5, mt: 2 }}>{[['Exchange closing fills for cells', totalProfit], ['Closing now', run?.session_current_net_usdt], ['Peak', run?.session_peak_net_usdt], ['Protection threshold', run?.session_floor_usdt], ['SL risk', run?.session_risk_usdt]].map(([label, value]) => <Box key={label}><Typography variant="caption" color="text.secondary">{label}</Typography><Typography fontWeight={900}>{value == null ? '—' : `${money2(value)} USDT`}</Typography></Box>)}</Box> : null}
      </GridSessionCard>
      {positionsError ? <Alert severity="warning" action={<Button color="inherit" size="small" onClick={() => loadPositions(false)}>Retry</Button>}>Exchange positions are temporarily unavailable: {positionsError}</Alert> : null}
      {visibleRunSymbols.map((row) => <PositionControls key={row.symbol} symbol={row.symbol} row={row} onAutoMargin={changeAutoMarginPolicy} onDownside={changeDownsidePolicy} autoMarginRequest={autoMarginRequestFor(row.symbol)} downsideRequest={downsideRequestFor(row.symbol)} buyStreakRequest={buyStreakRequestFor(row.symbol)} automationRequest={automationRequestFor(row.symbol)} onConfirmedAutomation={tradingMode === 'DEMO' ? confirmAutomation : undefined} latestAutomationRow={tradingMode === 'DEMO' ? latestAutomationRow : undefined} settingsDisabled={sessionControlsDisabled} position={gridPositionForSymbol(row, positions)} positionOnly={row.status === 'POSITION_ONLY'} disabled={sessionControlsDisabled || positionsLoading || Boolean(positionsError)} onDone={refreshPositionData} onNotice={setNotice} protectionRequest={keepProtectionEdit?.symbol === row.symbol ? keepProtectionRequest : null} tradingMode={tradingMode} positionState={symbolPositionState(row)}>{(positionControls) => <Card variant="outlined"><CardContent>{row.status === 'ENTERING' && row.entry_price != null ? <Alert severity="info" sx={{ mb: 1 }}>Awaiting entry at {row.entry_price} USDT · BUY PostOnly. The grid appears after the order fills completely. To cancel, use “Cancel pending entry”.</Alert> : null}<Stack direction="row" spacing={1} alignItems="center" useFlexGap flexWrap="wrap"><WorkingCoinTitle row={row} position={gridPositionForSymbol(row, positions)} positionLoading={positionsLoading} /><GridStrategyInfo row={row} />{scopedPairs(lifebuoyHistory.rows, [accountId], { runId: row.run_id, symbol: row.symbol }).length > 0 ? <Chip size="small" color="info" variant="outlined" label="Lifebuoy" /> : null}<Box flexGrow={1} sx={{ display: { xs: 'none', md: 'block' } }} /><GridExtraBuyControl row={row} exchange={exchange} disabled={sessionControlsDisabled || liveBlocked || positionsLoading || Boolean(positionsError)} nativeOrders={exchangeOrders} snapshotReady={exchangeSnapshotAvailable && !ordersLoading && !ordersError} onDone={refreshPositionData} /><GridLifebuoyControl hideTrigger open={lifebuoyKey === `${accountId}:${row.symbol}`} onOpenChange={(value) => setLifebuoyKey(value ? `${accountId}:${row.symbol}` : null)} row={row} onAutoMargin={changeAutoMarginPolicy} autoMarginBlockedReason={gridAutoMarginBlockedReason(tradingMode, row)} autoMarginRequest={autoMarginRequestFor(row.symbol)} position={gridPositionForSymbol(row, positions)} positionLoading={positionsLoading} positionError={positionsError} disabled={sessionControlsDisabled || liveBlocked || positionsLoading || Boolean(positionsError)} onDone={refreshPositionData} /><GridRestoreControl row={row} disabled={sessionControlsDisabled} open={restoreKey === `${accountId}:${row.symbol}`} onClose={() => setRestoreKey(null)} onDone={refreshPositionData} /><GridManagement tradingMode={tradingMode} lifebuoyBlocked={sessionControlsDisabled || liveBlocked || positionsLoading || Boolean(positionsError)} onLifebuoy={() => setLifebuoyKey(`${accountId}:${row.symbol}`)} partialCloseDisabled={positionsLoading || Boolean(positionsError)} partialCloseRecovery={partialCloseRecoveryFor(row)} onPartialCloseDone={refreshPositionData} row={row} positionState={symbolPositionState(row)} stateError={gridError} onRestore={(item) => setRestoreKey(`${accountId}:${item.symbol}`)} disabled={sessionControlsDisabled} liveBlocked={liveBlocked} buyBusy={cycleCommand?.buySymbol === row.symbol || Boolean(buyCommands[row.symbol])} onCycle={requestCyclePolicy} onAction={openSymbolAction} onBuyPause={(item) => setConfirmation({ ...buyPauseConfirmation(item.symbol, !item.buy_paused, item), confirmedRunId: run?.id })} /></Stack>
        {row.buy_paused && row.buy_pause_origin !== 'PROTECTION' ? <Alert severity={row.buy_pause_error ? 'warning' : 'info'} sx={{ mt: 1 }}>
          {row.buy_pause_state === 'PAUSED' ? 'Grid BUY on pause. SELL and TP/SL keep working.' : 'New BUY orders are blocked. We are expecting confirmed cancellations of purchases; SELL and TP/SL under supervision.'}
          {row.buy_pause_error ? ` ${row.buy_pause_error}` : ''}
        </Alert> : null}
        <GridCancellationHistory rows={row.order_cancellation_history} extraBuyMarginAdded={row.extra_buy_margin_added_usdt} extraBuyLatest={row.extra_buy_latest} />
        <WorkingCoinFacts row={row} position={gridPositionForSymbol(row, positions)} positionLoading={positionsLoading} exchange={exchange} positionControls={positionControls} />
        {row.status === 'POSITION_ONLY' ? <GridPositionStatus>The Lifebuoy pair orders are shown below.</GridPositionStatus> : null}
        <OrderFlow positionAverage={gridPositionForSymbol(row, positions)?.avgPrice} markPrice={positionsSnapshotAvailable && !positionsLoading && !positionsError ? gridPositionForSymbol(row, positions)?.markPrice : null} openingFreeze={row.opening_freeze} cellQuantity={row.quantity_per_cell} partialRule={row.partial_buy_sells_enabled === true} fixedPairTargets={row.geometry_parameters?.pairClosePolicy === 'ACTUAL_SOURCE_STEP_V1'} shiftEnabled={row.status === 'RUNNING' && row.automation_controls?.shift === true} positionControls={positionControls} accountTitle={account?.title} onPriceChanged={refreshPositionData} orders={row.orders} exchangeOrders={exchangeOrders} pairs={lifebuoyHistory.rows} accountId={accountId} runId={row.run_id} symbol={row.symbol} cycleNumber={row.cycle_number} cycleGeneration={row.cycle_generation} takeProfitPrice={row.take_profit_price} exchangeSnapshotAvailable={exchangeSnapshotAvailable} loading={ordersLoading} error={ordersError} />
      </CardContent></Card>}</PositionControls>)}
    </> : null}

    <CompletedProcessReport api={api} account={account} gridRows={completedHistory}
      gridLoading={historyLoading} gridError={historyError} reloadGrid={() => loadHistory(false)}
      onOpenGrid={openCycleReport} />

    <GridCycleReport open={Boolean(cycleReport)} onClose={closeCycleReport} loading={cycleReportLoading} error={cycleReportError} report={cycleReport} onRefresh={cycleReport ? () => openCycleReport(cycleReport.cycle, { refresh: true }) : undefined} />
    <Dialog open={creationOpen} onClose={() => !creationBusy && setCreationOpen(false)} fullWidth maxWidth="lg">
      <DialogTitle>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'center' }} justifyContent="space-between">
          <span>New grid</span>
          <TextField select size="small" label="Grid type" value={gridType} disabled={creationBusy || operationLocked}
            onChange={event => setGridType(event.target.value)} sx={{ minWidth: 220 }}>
            <MenuItem value="LONG">Ordinary · LONG</MenuItem>
            <MenuItem value="SHORT">Ordinary · SHORT</MenuItem>
            <MenuItem value="NEUTRAL">Neutral</MenuItem>
          </TextField>
        </Stack>
      </DialogTitle>
      <DialogContent dividers>
        {gridType !== 'LONG' ? <Box ref={setNeutralSetupContainer} /> : <>
          {!running && notice?.severity === 'error' ? <Alert severity="error" sx={{ mb: 2 }}>{notice.text}</Alert> : null}
          {busy === 'start' ? <Alert severity="info" sx={{ mb: 2 }}>Checking parameters and submitting the launch request. Waiting for the server response…</Alert> : null}
          {running && addError ? <Alert severity="error" sx={{ mb: 2 }}>{addError}</Alert> : null}
          {running && addAvailability.length ? <Alert severity="info" sx={{ mb: 2 }}>Already running: {addAvailability.map(row => `${row.symbol} · ${['GRID', 'NEUTRAL'].includes(row.owner) ? 'Grid' : row.owner === 'CALCULATOR' ? 'Calculator' : 'Unconfirmed'}`).join(', ')}</Alert> : null}
          {!running && launchBlocked ? <Alert severity="info" sx={{ mb: 2 }}>We check whether the account is occupied by a neutral grid before launching...</Alert> : null}
          {creationDraft ? <GridSetupForm adding={running} draft={creationDraft} setDraft={running ? editAddDraft : setDraft}
            quote={creationQuote} setQuote={running ? setAddQuote : setQuote} tradingMode={tradingMode}
            options={options} busy={busy} workerOnline={data.workerOnline} liveBlocked={liveBlocked} launchBlocked={!running && launchBlocked}
            blockedSymbols={running ? addAvailability.map(row => row.symbol) : neutralState.runs.map(run => run.symbol)}
            maxCoins={running ? Math.max(0, MAX_COINS - new Set(addAvailability.filter(row => row.owner === 'GRID').map(row => row.symbol)).size) : MAX_COINS}
            onCalculate={running ? calculateAddition : () => action('calculate', () => api.calculateMultiGrid(gridRequestConfig(draft)))}
            onSave={running ? undefined : () => action('save', () => api.saveMultiGrid(gridRequestConfig(draft)))}
            onStart={running
              ? () => setConfirmation({ type: 'ADD_SYMBOLS', config: gridRequestConfig(addDraft), title: 'Add selected coins', description: `Separate entries (Market or selected PostOnly price) for ${addDraft.symbols.filter(row => row.enabled).map(row => row.symbol).join(', ')}.`, details: [`Margin required: ${money2(addQuote.requiredMarginUsdt)} USDT.`, 'The existing grids continue to work.'], confirmLabel: 'Start selected coins', confirmColor: 'success' })
              : () => setConfirmation({ type: 'START', title: 'Start Grid', description: `CoinHelm will launch a Grid for the selected coins on ${tradingMode === 'LIVE' ? 'Live' : 'Demo'}.`, details: [`Initial purchase: ${initialGridLots(draft)} cells — ${initialGridLots(draft) - 1} for SELL and 1 for overall TP (included in the selected cell count).`, 'With a specified price, wait for the BUY PostOnly to fill fully; without a price, use Market. The maker fee rate applies to PostOnly.', 'After confirmed full entry, Grid cells will appear; partial volume remains under TP/SL.', `Coins: ${selected.join(', ')}.`], confirmLabel: 'Start Grid', confirmColor: 'success' })}
          /> : null}
        </>}
      </DialogContent>
      <DialogActions><Button disabled={creationBusy} onClick={() => setCreationOpen(false)}>Close</Button></DialogActions>
    </Dialog>
    <ConfirmationDialog
      open={Boolean(confirmation)}
      title={confirmation?.title || ''}
      description={confirmation?.description || ''}
      details={confirmation?.details || []}
      confirmLabel={confirmation?.confirmLabel}
      confirmColor={confirmation?.confirmColor}
      busy={Boolean(busy)}
      onCancel={() => setConfirmation(null)}
      confirmDisabled={operationLocked || Boolean(stopConfirmationReason || cycleConfirmationReason || buyConfirmationReason)}
      actionError={stopConfirmationReason || cycleConfirmationReason || buyConfirmationReason || (confirmation?.type === 'START' && notice?.severity === 'error' ? notice.text : undefined)}
      onConfirm={confirmWorkspaceAction}
    />
    {symbolAction ? <GridSymbolActionDialog key={`${symbolAction.kind}:${symbolAction.symbol}`}
      kind={symbolAction.kind} symbol={symbolAction.symbol} readQuote={api.quoteGridClose}
      positionState={symbolPositionState(runSymbols.find((row) => row.symbol === symbolAction.symbol))}
      keepProtection={keepProtection} onEditProtection={keepProtectionEditReason === '' ? startKeepProtectionEdit : undefined}
      editProtectionReason={keepProtectionEditReason && keepProtectionEditReason !== keepConfirmationReason ? keepProtectionEditReason : undefined}
      focusEditProtection={tradingMode === 'DEMO' && symbolAction.kind === 'KEEP' && symbolAction.focusEditProtection === true && keepProtectionEditReason === ''}
      busy={Boolean(busy)} disabled={operationLocked || Boolean(keepConfirmationReason || symbolStopPositionReason)} actionError={keepConfirmationReason || symbolStopPositionReason} onCancel={() => setSymbolAction(null)}
      onConfirm={confirmSymbolAction} /> : null}
  </Stack>;
}

export default function GridPage() {
  return <ModuleAccountGate module="GRID">{(account) => <GridWorkspace key={`${account.id}:${account.tradingMode}`} accountId={account.id} tradingMode={account.tradingMode} exchange={account.exchange} />}</ModuleAccountGate>;
}
