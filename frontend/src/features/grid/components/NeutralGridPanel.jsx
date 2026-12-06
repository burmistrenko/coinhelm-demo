import { readGridWorkspace, saveGridWorkspace } from '../gridWorkspaceState';
import { replenishmentLabel, shortReplenishmentHelp } from '../gridReplenishment';
import { PlannedGridRange } from './GridRangeDisplay';
import { localizedNumberFormat } from '../../../i18n/format';
import FormControlLabel from '../../../components/ControlLabel';
import { useGridOperations } from './GridOperationsProvider';
import { currentGridProtectionDraft, gridProtectionPolicyValues, gridProtectionDraftChanged, gridProtectionPositionRequest, validPositionTpDraft, separateNativeTpEditor } from '../gridProtectionDraft';
import { autoMarginNotification, autoMarginSettingsMessage } from '../autoMarginNotification';
import { notifyCoinStarted } from '../../liquidation/liquidationReminder';
import { directedBudgetFacts } from '../budgetDisplay';
import PartialPositionClose from '../../positions/components/PartialPositionClose';
import GridEntryQuote from './GridEntryQuote';
import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Alert, Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent,
  DialogTitle, MenuItem, Skeleton, Stack, Switch, TextField, Typography,
} from '@mui/material';
import CalculateOutlinedIcon from '@mui/icons-material/CalculateOutlined';
import PlayArrowOutlinedIcon from '@mui/icons-material/PlayArrowOutlined';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import TimerOutlinedIcon from '@mui/icons-material/TimerOutlined';
import ReplayOutlinedIcon from '@mui/icons-material/ReplayOutlined';
import PauseCircleOutlineOutlinedIcon from '@mui/icons-material/PauseCircleOutlineOutlined';
import { useAccount } from '../../../app/AccountContext';
import ConfirmationDialog from '../../../components/ConfirmationDialog';
import GridSymbolActionDialog from './GridSymbolActionDialog';
import NeutralGridFacts from './NeutralGridFacts';
import GridCompletionNotice from './GridCompletionNotice';
import GridMarginReturn from './GridMarginReturn';
import GridProtectionPreview from './GridProtectionPreview';
import RetainedNativeTp from './RetainedNativeTp';
import GridSessionCard from './GridSessionCard';
import {
  GridAutoMarginSetting, GridCoinDialog, gridLifecycleActions, GridManagementMenu, GridMarginAmount,
  GridMarginSettings, GridProtectionSections, GridSettingsFacts,
} from './GridCoinSettings';
import { GridCreationFields, GridCreationForm, GridCreationNumber, GridCreationProtectionFields } from './GridCreationForm';
import { GridPositionBuildFacts } from './GridPositionBuild';
import { neutralGridCenter } from '../neutralGridDisplay';
import { gridPositionState } from '../gridPositionControl';
import GridCoinTitle, { GridStrategyBadge } from './GridCoinTitle';
import { formatPositionPrice, formatOpenOrderDistance, positionPriceChangePct } from '../../dashboard/dashboardDisplay';

const number = value => value == null || value === '' ? '—' : Number(value).toLocaleString('en-US', { maximumFractionDigits: 8 });
const marginAmountDisplay = localizedNumberFormat({ minimumFractionDigits: 2, maximumFractionDigits: 2 });
const runLabels = { RUNNING: 'Running', STARTING: 'Setting up cells', STOPPING: 'Finishing', POSITION_ONLY: 'Position only', ERROR: 'Connection check required', RESTARTING: 'Calculating the next cycle' };
const stopWhenFlatTitle = 'Stop after position is closed';
import { gridSellStrategies, gridSellStrategyLabel } from '../gridSellStrategy';
import { gridTpEdgePolicy, gridTpHelp } from '../gridTpPolicy.js';
const exitReason = trigger => ({ EMERGENCY_BROKEN_GRID: 'Emergency close · grid broken', LIQUIDATION: 'Liquidation on the exchange', TAKE_PROFIT: 'Take Profit', STOP_LOSS: 'Stop Loss', GRID_UPSIDE_PROTECTION: 'SELL grid exit protection',
  SESSION_PROTECTION: 'Session profit protection', ENOUGH_PROFIT: 'Session profit target achieved' }[trigger?.reason] || trigger?.reason || 'Protection');
const exitHelp = 'For a new grid, TP is measured from the last closing order; blank means 0.5%. SL uses the current LONG or SHORT average entry price. When Mark reaches the level, CoinHelm cancels grid orders and closes the remaining position at market. Mark monitoring requires a running CoinHelm worker.';
const normalizePct = value => String(value ?? '').trim().replace(',', '.') || null;
const validPct = value => {
  const pct = normalizePct(value);
  return pct == null || (/^\d*\.?\d+$/.test(pct) && Number(pct) > 0 && Number(pct) < 100);
};
const exitValues = source => ({ takeProfitPct: normalizePct(source.takeProfitPct),
  stopLossPct: source.stopLossEnabled === false ? null : normalizePct(source.stopLossPct) });
const validExitValues = source => validPct(source.takeProfitPct) && validPct(source.stopLossPct);
const initialConfig = (mode, type) => type === 'SHORT'
  ? { gridType: 'SHORT', symbol: '', budget: '', leverage: '', buyCells: '', sellCells: '', stepPct: '', maxCycles: null }
  : mode === 'LIVE'
  ? { symbol: '', budget: '', leverage: '', cellsPerSide: '', stepPct: '' }
  : { symbol: 'SOLUSDT', budget: '300', leverage: '2', cellsPerSide: 3, stepPct: '0.5', demoMakerFeePct: '0.1', demoTakerFeePct: '0.1' };

function ExitProtectionInputs({ values, change, disabled, short, nativeTp = false, cycleNativeTp = true, tpFromLastBuy = true, edgePolicy = true }) {
  const slEnabled = values.stopLossEnabled ?? Boolean(normalizePct(values.stopLossPct));
  const field = key => ({
    label: key === 'takeProfitPct' ? (edgePolicy ? 'TP, % from the last order' : values.positionTpMode ? "TP, % from the position's average entry price" : short ? tpFromLastBuy ? 'TP, % from the last BUY' : 'TP, % from the first SELL' : 'TP, % from the average entry price') : (short ? 'SL, % from the first SELL' : 'SL, % from the average entry price'),
    type: 'text', value: values[key], disabled: disabled || (nativeTp && key === 'takeProfitPct') || (short && key === 'stopLossPct' && !slEnabled),
    onValue: value => change(key, value),
    slotProps: { htmlInput: { inputMode: 'decimal' } },
    error: key === 'takeProfitPct' && values.positionTpMode ? !validPositionTpDraft(values) : !validPct(values[key]),
    helperText: key === 'takeProfitPct' && edgePolicy ? gridTpHelp : key === 'takeProfitPct' && values.positionTpMode && !values.nativePercentUnknown ? 'The percentage of movement from the average price of the remaining position, without leverage and fees. When saving, sets the TP price by exchange step.' : key === 'takeProfitPct' && values.nativePercentUnknown ? 'The current exchange TP price has not been confirmed. The saved request is not shown as a valid percentage.' : nativeTp && key === 'takeProfitPct' ? 'Software TP has been replaced by exchange TP. Its price changes in the block below.' : !validPct(values[key]) ? 'Enter a percentage greater than 0 and less than 100'
      : short && key === 'takeProfitPct' ? (tpFromLastBuy ? 'Percentage below the last BUY cell, beyond the full order ladder. Leave blank for automatic TP below the last BUY.' : 'Saved basis for this cycle: percentage from the first SELL. Leave blank for automatic TP below the last BUY.') : cycleNativeTp && key === 'takeProfitPct' ? 'Percentage of the average position price. Changes the exchange PostOnly TP for the remaining quantity.' : 'Leave blank to disable protection',
  });
  return <>
    {nativeTp ? <GridCreationNumber label="Stop Loss, %" {...field('stopLossPct')} /> : <GridCreationProtectionFields takeProfit={field('takeProfitPct')} stopLoss={field('stopLossPct')} />}
    {short ? <FormControlLabel label="Stop Loss" control={<Switch checked={slEnabled} disabled={disabled}
      onChange={event => { change('stopLossEnabled', event.target.checked); if (!event.target.checked) change('stopLossPct', null); }} />} /> : null}
    <Typography variant="caption" display="block" color="text.secondary">{nativeTp || cycleNativeTp ? 'When enabled, TP for the remaining quantity is managed by an exchange Limit PostOnly order. When SL is enabled, CoinHelm monitors it and closes at market.' : short
      ? edgePolicy ? 'TP is below the last closing BUY; SL is above the first SELL. CoinHelm worker follows Mark Price.' : 'TP is below and SL above the first SELL price. The CoinHelm worker monitors Mark Price, cancels orders and closes the remaining quantity at market.'
      : exitHelp}</Typography>
  </>;
}

const autoMarginHelp = 'For LONG and SHORT, the goal is to double the distance to liquidation. The margin top-up uses this account’s available USDT beyond the grid budget.';

function neutralReserveFacts(reserve) {
  const away = (price, edge) => number((Math.abs(Number(price) / Number(edge) - 1) * 100).toFixed(1));
  return [
    ['Liquidation reserve · 3% buffer beyond the edge', Number(reserve.liquidationReserveUsdt) > 0 ? `${number(reserve.liquidationReserveUsdt)} USDT · moved into the position margin when a position opens` : 'Not needed · the 3% buffer holds without a reserve'],
    ['Liquidation if every BUY fills', `${formatPositionPrice(reserve.liquidationIfAllBuys)} USDT · ${away(reserve.liquidationIfAllBuys, reserve.edgeBuyPrice)}% below the lower edge`],
    ['Liquidation if every SELL fills', `${formatPositionPrice(reserve.liquidationIfAllSells)} USDT · ${away(reserve.liquidationIfAllSells, reserve.edgeSellPrice)}% above the upper edge`],
  ];
}

function PlanValues({ plan, autoMarginEnabled = plan.autoMarginEnabled }) {
  return <><GridSettingsFacts facts={[
      ['Grid center', neutralGridCenter(plan) == null ? 'Unconfirmed' : `${formatPositionPrice(neutralGridCenter(plan))} USDT`],
      ['Planning budget', `${number(plan.budget)} USDT`],
      ...directedBudgetFacts(plan, 'SHORT'),
      ['Leverage', `${number(plan.leverage)}×`],
      ['Range, USDT', `${formatPositionPrice(plan.prices[0])} — ${formatPositionPrice(plan.prices.at(-1))}`],
      ['Range from entry / center, %', <PlannedGridRange plan={plan} />],
      ['Grid spacing', `${number(plan.stepPct)}%`],
      ...(plan.config?.closingStrategy === 'SOURCE_PAIRS_V1' ? [['Pair closing rule', plan.initialClosePolicy === 'INITIAL_ENTRY_LADDER_V1' ? 'Initial lots form a ladder; subsequent pairs are one step from their own entry' : plan.pairClosePolicy === 'ACTUAL_SOURCE_STEP_V1' ? 'One step from actual entry, including initial lots' : 'Saved ladder · separate migration required'], ...(plan.initialPairClosePrice ? [[plan.initialClosePolicy === 'INITIAL_ENTRY_LADDER_V1' ? 'Nearest closing order in the initial ladder' : 'Initial lot closing price', `${formatPositionPrice(plan.initialPairClosePrice)} USDT${plan.initialClosePolicy === 'INITIAL_ENTRY_LADDER_V1' ? ' · then at the grid step' : ' · each regular lot'}`]] : [])] : []),
      ...(plan.worstCellNetUsdt != null ? [['Estimated minimum of the pair', `${number(plan.worstCellNetUsdt)} USDT`]] : []),
      ...(plan.gridType === 'SHORT' ? [['Your minimum profit per cell', plan.config.minNetProfitUsdt == null ? 'Not set' : `${number(plan.config.minNetProfitUsdt)} USDT`]] : []),
      ['Cell quantity', `${number(plan.quantity)} ${plan.symbol.replace(/USDT$/, '')}`],
      ...(plan.gridType === 'SHORT' ? [[plan.retainedQuantity ? 'Retained position' : 'Initial SELL', `${number(plan.entryQuantity)} ${plan.symbol.replace(/USDT$/, '')}`]] : []),
      ...(plan.gridType === 'SHORT' ? [['BUY / SELL at the start', `${plan.config.positionBuildMode === 'GRADUAL' ? Math.max(0, Number(plan.initialPositionCells) - 1) : plan.centerIndex} BUY${plan.config.positionBuildMode !== 'GRADUAL' || Number(plan.initialPositionCells) > 0 ? ' + 1 TP' : ''} / ${plan.config.sellCells} SELL`], ['Take Profit', `${formatPositionPrice(plan.takeProfitPrice)} USDT${plan.config.takeProfitPct == null ? ' · automatically' : ''}`]] : []),
      ...(gridTpEdgePolicy(plan) && plan.gridType !== 'SHORT' ? [['TP at LONG', `${formatPositionPrice(plan.takeProfitLongPrice)} USDT · from SELL ${formatPositionPrice(plan.prices.at(-1))}`], ['TP at SHORT', `${formatPositionPrice(plan.takeProfitShortPrice)} USDT · from BUY ${formatPositionPrice(plan.prices[0])}`]] : []),
      ...(plan.gridType === 'SHORT' && plan.takeProfitReference === 'LAST_BUY' ? [[plan.config.takeProfitPct == null && plan.automaticTpLayoutReferencePrice ? 'Auto TP · last planned BUY' : 'TP reference · last BUY', `${formatPositionPrice(plan.config.takeProfitPct == null && plan.automaticTpLayoutReferencePrice ? plan.automaticTpLayoutReferencePrice : plan.takeProfitReferencePrice)} USDT`]] : []),
      [plan.gridType === 'SHORT' ? 'SHORT Position Limit' : 'Position limit in each direction', `${number(plan.maxPositionQty)} ${plan.symbol.replace(/USDT$/, '')}`],
      ...(plan.gridType !== 'SHORT' && plan.liquidationReserve ? neutralReserveFacts(plan.liquidationReserve) : []),
      ['Auto margin top-up', autoMarginEnabled ? 'Enabled' : 'Off'],
    ]} />{plan.initialOpeningAdmission?.status === 'WAITING_CLOSING_ROOM' ? <Alert severity="info" sx={{mt:1}}>{plan.initialOpeningAdmission.message}</Alert> : null}</>;
}

export default function NeutralGridPanel({ exchange, tradingMode, showSetup = false, setupType = 'NEUTRAL', setupContainer, options, onShowSetup, onSetupBusy, onStartAccepted, showSessionType, sessionDisabled, onStateChange, managedRun = null, onRefresh, liveEntryEnabled }) {
  const { api, accountId } = useAccount();
  const operations = useGridOperations();
  const [data, setData] = useState(() => readGridWorkspace(accountId).neutralData || null);
  const [loading, setLoading] = useState(true);
  const [config, setConfig] = useState(() => initialConfig(tradingMode, setupType));
  const [quote, setQuote] = useState(null);
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const [setupError, setSetupError] = useState('');
  const [confirm, setConfirm] = useState('');
  const [stopTargets, setStopTargets] = useState([]);
  const [settings, setSettings] = useState('');
  const [protectionDraft, setProtectionDraft] = useState(null);
  const [streakDraft, setStreakDraft] = useState('');
  const [profitExitDraft, setProfitExitDraft] = useState({ enabled: false, bufferPct: '0' });
  const [restoreQuote, setRestoreQuote] = useState(null);
  const [marginAmount, setMarginAmount] = useState('');
  const [marginRequestId, setMarginRequestId] = useState(null);
  const [infoOpen, setInfoOpen] = useState(false);
  const [managementOpen, setManagementOpen] = useState(false);
  const current = useRef(accountId); current.current = accountId;
  const alive = useRef(false);
  const request = useRef(null);
  const revision = useRef(0);
  const eligible = ['BYBIT', 'BINANCE'].includes(exchange) && ['DEMO', 'LIVE'].includes(tradingMode);
  const live = tradingMode === 'LIVE';
  const liveBlocked = live && (managedRun ? liveEntryEnabled : data?.liveEntryEnabled) !== true;
  const environment = live ? 'Live' : 'Demo';
  const run = managedRun?.run;
  const short = run?.plan?.gridType === 'SHORT';
  const shortSetup = setupType === 'SHORT';
  const setupMatches = shortSetup === (config.gridType === 'SHORT');
  const runItems = data?.runs || (data?.run && data.run.status !== 'STOPPED' ? [{ run: data.run, orders: data.orders || [] }] : []);
  const existingShortSession = runItems.find(item => item.run.short_session_settings)?.run.short_session_settings;
  const active = Boolean(run && run.status !== 'STOPPED');
  const autoMarginNotice = autoMarginNotification(run?.auto_margin_state, { enabled: active && run?.auto_margin_enabled, symbol: run?.symbol, exchange });
  async function load() {
    const scope = accountId;
    try {
      const result = await api.getNeutralGrid();
      if (alive.current && current.current === scope) {
        saveGridWorkspace(scope, { neutralData: result });
        setData(result); setError(''); setLoading(false);
        const runs = result.runs || (result.run && result.run.status !== 'STOPPED' ? [{ run: result.run }] : []);
        onStateChange({ loaded: true, runs: runs.map(item => item.run) });
      }
    } catch (e) {
      if (protectionId && !protectionAccepted) operations.failProtection(protectionId,e.message);
      if (!protectionId && alive.current && current.current === scope) { setError(e.message); setLoading(false); }
    }
  }
  useEffect(() => {
    alive.current = true;
    if (managedRun) { setLoading(false); return () => { alive.current = false; }; }
    request.current = null; setPending(''); setData(readGridWorkspace(accountId).neutralData || null); setQuote(null); setError(''); setSetupError(''); setConfirm('');
    setConfig(initialConfig(tradingMode, setupType));
    const saved = readGridWorkspace(accountId).neutralData;
    const savedRuns = saved?.runs || (saved?.run && saved.run.status !== 'STOPPED' ? [{ run: saved.run }] : []);
    setLoading(eligible && !saved); onStateChange({ loaded: !eligible || Boolean(saved), runs: savedRuns.map(item => item.run) });
    if (!eligible) return () => { alive.current = false; };
    let stopped = false, reading = false;
    const refresh = async () => { if (stopped || reading || document.hidden) return; reading = true; try { await load(); } finally { reading = false; } };
    refresh(); const timer = setInterval(refresh, 10000); document.addEventListener('visibilitychange', refresh);
    return () => { alive.current = false; stopped = true; clearInterval(timer); document.removeEventListener('visibilitychange', refresh); };
  }, [accountId, eligible, exchange, tradingMode]);
  useEffect(() => {
    revision.current += 1;
    setConfig(initialConfig(tradingMode, setupType));
    setQuote(null); setSetupError(''); setConfirm('');
  }, [setupType, tradingMode]);
  async function action(kind, enabled) {
    if (request.current) return;
    const setupAction = kind === 'quote' || kind === 'start';
    const operation = { scope: accountId, revision: revision.current }; request.current = operation; setPending(kind); setError('');
    if (setupAction) {
      setSetupError('');
      onSetupBusy?.(true);
    }
    let protectionId, protectionAccepted = false;
    try {
      let payload;
      if (kind === 'quote') payload = { ...config, ...exitValues(config), minNetProfitUsdt: normalizePct(config.minNetProfitUsdt),
        ...(shortSetup ? { entryPrice: normalizePct(config.entryPrice), sessionEnoughProfitUsdt: normalizePct(config.sessionEnoughProfitUsdt),
          ...(existingShortSession || {}) } : {}),
        ...(live ? { demoMakerFeePct: null, demoTakerFeePct: null } : {}) };
      else if (kind === 'start') payload = { quoteId: quote.quoteId };
      else if (kind === 'stop-all') payload = { runIds: stopTargets.map(item => item.id) };
      else {
        payload = { runId: run.id };
        if (['stop-when-flat', 'stop-after-short-cycle', 'short-shift', 'short-extra-buy', 'short-sell-pause'].includes(kind)) Object.assign(payload, { enabled });
        if (kind === 'short-sell-streak') Object.assign(payload, { limit: streakDraft === '' ? null : Number(streakDraft) });
        if (kind === 'short-profit-exit') Object.assign(payload, profitExitDraft);
        if (kind === 'short-restore') Object.assign(payload, { quoteId: restoreQuote.quoteId });
        if (kind === 'auto-margin') Object.assign(payload, { enabled, revision: run.auto_margin_revision });
        if (kind === 'protection') Object.assign(payload, exitValues(gridProtectionPolicyValues(protectionDraft)), gridProtectionPositionRequest(protectionDraft), { revision: protectionDraft.revision });
        if (kind === 'add-margin') Object.assign(payload, { amountUsdt: normalizePct(marginAmount), requestId: marginRequestId });
      }
      if (kind === 'protection') protectionId = operations.beginProtection({accountId:operation.scope,runId:run.id,symbol:run.symbol,baselineOrdersObservedAt:run.snapshot?.ordersObservedAt,requestedTp:payload.takeProfitPct,requestedSl:payload.stopLossPct,nativeTp:Boolean(run.cycle_native_tp_enabled && (!run.retained_tp_mode || run.retained_tp_mode==='SOFTWARE') && (payload.positionTakeProfitPct != null || Number(payload.takeProfitPct || 0)!==Number(run.take_profit_pct || 0)))});
      const result = await api.neutralGrid(kind, payload);
      if (protectionId) { operations.acceptProtection(protectionId,result.protectionRevision); protectionAccepted = true; }
      if (kind === 'start' || kind === 'short-restore') notifyCoinStarted(operation.scope, kind === 'start' ? config.symbol : run.symbol, result.runId);
      if (!alive.current || current.current !== operation.scope) return;
      if (kind === 'quote') { if (revision.current === operation.revision) setQuote(result); }
      else if (kind === 'short-restore-quote') setRestoreQuote(result);
      else {
        if (kind === 'protection') setProtectionDraft(old => ({ ...old, revision: result.protectionRevision }));
        setQuote(null); setConfirm(''); await (onRefresh ? onRefresh() : load());
        if (kind === 'short-restore') { setRestoreQuote(null); setSettings(''); }
        if (kind === 'start' && alive.current && current.current === operation.scope) onStartAccepted?.();
        if (kind === 'add-margin') {
          setMarginAmount('');
          if (result.status === 'REJECTED') setError('The exchange rejected the margin top-up.');
          if (result.status === 'UNCERTAIN') setError('Margin top-up requires reconciliation. Resubmission is blocked.');
        }
      }
    } catch (e) {
      if (protectionId && !protectionAccepted) operations.failProtection(protectionId,e.message);
      if (!protectionId && alive.current && current.current === operation.scope) {
        if (setupAction) setSetupError(e.message);
        else setError(e.message);
      }
    }
    finally {
      if (request.current === operation) {
        request.current = null;
        if (alive.current && current.current === operation.scope) {
          setPending('');
          if (setupAction) onSetupBusy?.(false);
        }
      }
    }
  }
  if (!eligible && !showSetup) return null;
  if (!eligible) return <Alert severity="info">Select your Binance or Bybit Live or Demo account at the top of the page.</Alert>;
  if (!active && !showSetup && !error && !runItems.length && !data?.lastProtectionStop) return null;
  const change = (key, value) => { revision.current += 1; setConfig(old => ({ ...old, [key]: value })); setQuote(null); };
  const shown = active ? run.plan : setupMatches ? quote?.plan : null;
  const missingSetupFields = [
    [config.symbol?.trim(), 'coin'], [config.budget, 'budget per coin'],
    [config.leverage, 'leverage'], [config.stepPct, 'grid spacing'],
    ...(shortSetup ? [[config.buyCells, 'number of BUY cells'], [config.sellCells, 'number of SELL cells']]
      : [[config.cellsPerSide, 'number of cells per side']]),
  ].filter(([value]) => !value).map(([, label]) => label);
  const state = run?.snapshot;
  const positionState = gridPositionState(state?.observedAt ? state.position?.size : null);
  const priceMovePct = Number(state?.markPrice) > 0
    ? positionPriceChangePct(short ? state?.position?.avgPrice : neutralGridCenter(run?.plan), state.markPrice)
    : null;
  const busy = Boolean(pending);
  const closeBlocked = run?.status === 'STOPPING' && run.protection_trigger?.reason !== 'GRID_UPSIDE_PROTECTION';
  const stopWhenFlat = run?.stop_when_flat === true;
  const stopAfterCycle = run?.short_stop_after_cycle === true;
  const maxCycles = run?.plan?.config && Object.hasOwn(run.plan.config, 'maxCycles') ? run.plan.config.maxCycles : 1;
  const manualSellPause = run?.short_pause_origin === 'MANUAL';
  const streakPaused = run?.short_pause_origin === 'STREAK';
  const nextCycleAvailable = !stopAfterCycle && !manualSellPause && (maxCycles == null || run?.short_cycle_number + 1 < maxCycles);
  const waitingForFlat = stopWhenFlat && ['RUNNING', 'ERROR'].includes(run.status);
  const groups = ['NEUTRAL', 'SHORT'].map(type => ({ type, items: runItems.filter(item => (item.run.plan?.gridType || 'NEUTRAL') === type) }));
  const sessionStopping = pending === 'stop-all' || stopTargets.some(item => runItems.find(({ run }) => run.id === item.id)?.run.status === 'STOPPING');
  const lastStop = data?.lastProtectionStop;
  const canManagePosition = ['RUNNING', 'POSITION_ONLY'].includes(run?.status);
  const canAddMargin = canManagePosition && !busy && !liveBlocked && Number(run?.snapshot?.position?.size) > 0
    && !['SUBMITTING', 'UNCERTAIN', 'ACCEPTED'].includes(run?.auto_margin_transfer?.status);
  const validMargin = /^\d+(\.\d{1,4})?$/.test(normalizePct(marginAmount) || '') && Number(normalizePct(marginAmount)) > 0;
  const protectionLocked = busy || operations.protectionEdits.some(edit=>edit.accountId===accountId && String(edit.runId)===String(run?.id) && ['SENDING','VERIFYING'].includes(edit.phase)) || !canManagePosition || run?.protection_revision == null;
  const openSettings = (section) => {
    setError('');
    if (section === 'PROTECTION') {
      setStreakDraft(run.plan.config.sellStreakLimit ?? '');
      setProfitExitDraft({ enabled: Boolean(run.plan.config.upsideProtectionEnabled), bufferPct: run.plan.config.upsideProfitBufferPct ?? '0' });
      setProtectionDraft(currentGridProtectionDraft(run, managedRun?.orders || []));
    }
    setSettings(section);
  };
  const changedProtection = gridProtectionDraftChanged(protectionDraft);
  const card = active ? <Card variant="outlined" sx={{ minWidth: 0 }}><CardContent>
      <Stack direction="row" alignItems="center" spacing={1} useFlexGap flexWrap="wrap">
          <GridCoinTitle
            symbol={run.symbol}
            priceMovePct={priceMovePct}
            priceReference={short ? 'average position price' : 'neutral grid center'}
            startedAt={run.created_at}
            startedLabel={`Launch: ${new Date(run.created_at).toLocaleString('en-US')}`}
          >
            {run.status !== 'RUNNING' ? <Chip size="small" label={short && run.status === 'STARTING' ? 'We are waiting for the initial SELL' : runLabels[run.status] || run.status} color={run.status === 'ERROR' ? 'error' : 'warning'} /> : null}
          </GridCoinTitle>
          <GridStrategyBadge symbol={run.symbol} label={short ? `SHORT · ${gridSellStrategyLabel(run.plan.config.closingStrategy || 'POSITION_AVERAGE')}` : 'Neutral Grid'} onClick={() => setInfoOpen(true)} />
          <Box flexGrow={1} sx={{ display: { xs: 'none', md: 'block' } }} />
          <GridManagementMenu symbol={run.symbol} open={managementOpen} onOpen={() => setManagementOpen(true)}
            onClose={() => setManagementOpen(false)} actions={[...gridLifecycleActions({
              positionState,
              keep: { blocked: busy || ['STOPPING', 'POSITION_ONLY'].includes(run.status), action: () => { setError(''); setConfirm('keep-position'); } },
              close: { blocked: busy || closeBlocked, action: () => { setError(''); setConfirm('stop'); } },
            }), ...(short && run.status === 'POSITION_ONLY' ? [{
              title: 'Restore Grid', text: 'Calculate Grid cells for the retained position within the original cycle.',
              icon: ReplayOutlinedIcon, color: 'success', blocked: busy || liveBlocked,
              action: () => { setRestoreQuote(null); setError(''); setSettings('RESTORE'); },
            }] : []), ...(short && ['STARTING', 'RUNNING', 'STOPPING', 'RESTARTING'].includes(run.status) ? [{
              title: stopAfterCycle ? 'Continue cycles' : 'End after cycle',
              text: stopAfterCycle ? 'Allow further cycles within the specified limit.' : 'Let the current cycle finish, then prevent re-entry.',
              icon: stopAfterCycle ? PlayArrowOutlinedIcon : PauseCircleOutlineOutlinedIcon,
              color: stopAfterCycle ? 'success' : 'secondary', blocked: busy,
              action: () => action('stop-after-short-cycle', !stopAfterCycle),
            }] : []), ...(short && canManagePosition ? [{
              title: 'Restart', text: 'Close the current position and calculate a new cycle from the fresh price.',
              icon: ReplayOutlinedIcon, color: 'success', blocked: busy || liveBlocked || !nextCycleAvailable,
              action: () => setConfirm('restart-short'),
            }] : []), ...(short && run.status === 'RUNNING' ? [{
              title: manualSellPause ? 'Resume SELL' : 'Pause SELL',
              text: manualSellPause ? 'Allow new opening SELL orders after checks.' : 'Cancel opening SELL orders. Closing BUY orders and TP/SL continue working.',
              icon: manualSellPause ? PlayArrowOutlinedIcon : PauseCircleOutlineOutlinedIcon,
              color: manualSellPause ? 'success' : 'warning', blocked: busy || (manualSellPause && liveBlocked),
              action: () => setConfirm('short-sell-pause'),
            }] : []), ...((run.status === 'RUNNING' && positionState === 'OPEN') || waitingForFlat ? [{
              title: waitingForFlat ? 'Cancel delayed stop' : stopWhenFlatTitle,
              text: waitingForFlat ? 'The grid will continue to work after the position is closed.'
                : 'The grid continues until the exchange confirms there is no open position. Remaining cell orders are then canceled.',
              icon: TimerOutlinedIcon, color: 'secondary', blocked: busy,
              action: () => {
                setError('');
                if (waitingForFlat) action('stop-when-flat', false);
                else setConfirm('stop-when-flat');
              },
            }] : [])]}>
            {/* Demo-only remount when the run or SHORT cycle changes; drops stale quote/modal/late responses. */}
            <PartialPositionClose key={tradingMode === 'DEMO' ? JSON.stringify(['grid-neutral', run.id == null ? null : String(run.id), run.short_cycle_number == null ? null : String(run.short_cycle_number)]) : undefined}
              trigger="management" symbol={run.symbol} disabled={busy || !['RUNNING', 'POSITION_ONLY'].includes(run.status)} onDone={onRefresh} />
          </GridManagementMenu>
      </Stack>
      {loading ? <Skeleton variant="rounded" height={150} /> : <>
        {state?.observedAt && Number(state.signedQuantity)!==Number(state.expectedQuantity) ? <Alert severity="warning" sx={{mb:1.5}}>
          Exchange: {number(state.signedQuantity)} {run.symbol.replace(/USDT$/,'')}. Grid activity log: {number(state.expectedQuantity)}. Quantities do not match. New entries are blocked and the closing reason needs reconciliation.
        </Alert> : null}
        <NeutralGridFacts run={run} allOrders={managedRun.orders || []} exchange={exchange} positionState={positionState} onOpenSettings={openSettings} />
        {run.auto_margin_transfer?.source === 'MANUAL' && ['SUBMITTING', 'ACCEPTED', 'UNCERTAIN'].includes(run.auto_margin_transfer.status) ? <Alert severity="info" sx={{ mt: 1 }}>Manual margin top-up awaits reconciliation with the exchange.</Alert> : null}
        {waitingForFlat ? <Alert severity="info" sx={{ mt: 1 }}>Delayed stop enabled. We are waiting for the exchange to confirm the absence of a position.</Alert> : null}
        {short && stopAfterCycle ? <Alert severity="info" sx={{ mt: 1 }}>SHORT will stop after the current cycle.</Alert> : null}
        {short && (manualSellPause || streakPaused) ? <Alert severity="warning" sx={{ mt: 1 }}>
          {manualSellPause ? 'Manual pause SELL.' : 'Protective pause SELL.'} Closing BUY and TP/SL continue to work.
          {run.short_streak_state?.error ? ` ${run.short_streak_state.error}` : ''}
        </Alert> : null}
        {run.status === 'STOPPING' && run.exit_mode === 'KEEP_POSITION' ? <Alert severity="info" sx={{ mt: 1 }}>
          {stopWhenFlat ? 'The exchange confirmed a zero position size. Canceling the remaining cell orders and checking the position again.'
            : 'Canceling cell orders and reconciling the remaining position.'}
        </Alert> : null}
        {run.status === 'POSITION_ONLY' && stopWhenFlat ? <Alert severity="warning" sx={{ mt: 1 }}>
          An order filled while stopping. Cell orders were canceled, but the remaining position is still open on the exchange.
        </Alert> : null}
        {run.protection_trigger ? <Alert severity="info" sx={{ mt: 1 }}>
          {exitReason(run.protection_trigger)}{run.protection_trigger.markPrice ? ` · Mark ${formatPositionPrice(run.protection_trigger.markPrice)}` : ''}.
          {run.exit_mode === 'KEEP_POSITION' ? ' We cancel the orders and leave the position.' : ' Canceling orders and closing the remaining position.'}
        </Alert> : null}
        {run.status === 'RUNNING' && state?.rangeState === 'OUTSIDE' ? <Alert severity="warning" sx={{ mt: 1 }}>Price outside the range. {short ? 'Orders remain at calculated levels.' : 'New cell orders are waiting for the price to return to the range.'} Enabled TP and SL remain in effect.</Alert> : null}
      </>}
      {pending ? <Alert severity="info" sx={{ mt: 2 }}>{pending === 'quote' ? 'Checking the parameters on the exchange...' : 'Processing the action…'}</Alert> : null}
      {error ? <EventNotice severity="error" sx={{ mt: 2 }} action={<Button size="small" color="inherit" disabled={busy} onClick={onRefresh || load}>Repeat reconciliation</Button>}>{error}</EventNotice> : null}
    </CardContent></Card> : null;
  const setup = showSetup && setupContainer ? createPortal(<GridCreationForm
    gridType={shortSetup ? 'SHORT' : 'NEUTRAL'}
    draft={config} change={change} busy={busy} disabled={sessionDisabled}
    symbols={{
      options, value: config.symbol ? [config.symbol] : [], blocked: runItems.map(item => item.run.symbol),
      onChange: ([symbol = '']) => change('symbol', symbol),
    }}
    coinDetails={!shortSetup ? <GridEntryQuote symbol={config.symbol} enabled={showSetup} /> : null}
    budget={{ value: config.budget, required: true, helperText: 'Required field. Budget for grid calculation.',
      onValue: value => change('budget', value) }}
    gridFields={shortSetup ? <>
      <TextField select size="small" label="Closing mode" helperText={config.closingStrategy === 'SOURCE_PAIRS_V1' ? gridSellStrategies.find(item => item.value === 'SOURCE_PAIRS_V1')?.description : undefined} value={config.closingStrategy || 'POSITION_AVERAGE'} onChange={event => { change('closingStrategy', event.target.value); if (event.target.value === 'SOURCE_PAIRS_V1') change('shiftEnabled', false); }}>
        {gridSellStrategies.map(item => <MenuItem key={item.value} value={item.value}>{item.label}</MenuItem>)}
      </TextField>
      <GridCreationNumber required label="Number of BUY cells" value={config.buyCells}
        helperText="Includes one cell reserved for the overall TP: 10 = 9 BUY + 1 TP."
        onValue={value => change('buyCells', value === '' ? '' : Number(value))} />
      <GridCreationNumber required label="Number of SELL cells" value={config.sellCells}
        onValue={value => change('sellCells', value === '' ? '' : Number(value))} />
      <Stack spacing={1}><GridCreationNumber label="First SELL price, USDT" value={config.entryPrice}
        helperText="Leave blank for Market. A price above the best BUY (bid) uses Limit PostOnly. Subsequent cycles use Market."
        onValue={value => change('entryPrice', value)} />
        <GridEntryQuote symbol={config.symbol} enabled={showSetup && shortSetup} />
      </Stack>
      <TextField select size="small" label="Cycles" value={config.maxCycles == null ? 'UNLIMITED' : 'LIMITED'}
        onChange={event => change('maxCycles', event.target.value === 'UNLIMITED' ? null : 1)}>
        <MenuItem value="UNLIMITED">No limit · ∞</MenuItem>
        <MenuItem value="LIMITED">Limit cycle count</MenuItem>
      </TextField>
      {config.maxCycles != null ? <GridCreationNumber label="Maximum cycles per coin" value={config.maxCycles}
        inputProps={{ min: 1, step: 1 }} onValue={value => change('maxCycles', value === '' ? '' : Number(value))} /> : null}
    </> : <GridCreationNumber label="Cells on each side" value={config.cellsPerSide}
      onValue={value => change('cellsPerSide', value === '' ? '' : Number(value))} />}
    showDemoFees={exchange === 'BYBIT' && !live}
    protectionFields={<ExitProtectionInputs values={config} change={change} disabled={busy} short={shortSetup} />}
    protectionDetails={shortSetup ? <Stack spacing={2}><GridCreationNumber label="SELL cells in a row without a closing BUY" value={config.sellStreakLimit}
      helperText="An empty field disables protection. The initial SELL does not count."
      inputProps={{ min: 1, step: 1 }} onValue={value => change('sellStreakLimit', value === '' ? null : Number(value))} />
      <FormControlLabel label="SELL grid exit protection" control={<Switch checked={Boolean(config.upsideProtectionEnabled)}
        onChange={event => change('upsideProtectionEnabled', event.target.checked)} />} />
      <Typography variant="body2" color="text.secondary">At 2 grid steps above the highest SELL, close the full quantity if accumulated earnings cover the loss, funding and fees. The closing price is capped by a FOK BUY order.</Typography>
      <GridCreationNumber label="Profit buffer, % of budget" value={config.upsideProfitBufferPct ?? '0'}
        disabled={!config.upsideProtectionEnabled} onValue={value => change('upsideProfitBufferPct', value)} />
      <FormControlLabel label="Profit protection for the entire Grid session"
        control={<Switch checked={Boolean((existingShortSession || config).sessionProfitProtectionEnabled)}
          disabled={Boolean(existingShortSession) || !normalizePct(config.stopLossPct)}
          onChange={event => change('sessionProfitProtectionEnabled', event.target.checked)} />} />
      <Typography variant="body2" color="text.secondary">Thresholds are calculated based on the Stop Loss risk of all coins in the SHORT session.</Typography>
      <GridCreationFields>
        {[
          ['sessionProfitActivationRiskPct', 'Activation profit, % of SL', '20'],
          ['sessionProfitRetainPeakPct', 'Retain, % of peak', '50'],
          ['sessionProfitMaxGivebackRiskPct', 'Max. giveback, % of SL', '20'],
          ['sessionEnoughProfitUsdt', 'Profit target, USDT', ''],
        ].map(([key, label, fallback]) => <GridCreationNumber key={key} label={label} value={(existingShortSession || config)[key] ?? fallback}
          disabled={Boolean(existingShortSession) || !config.sessionProfitProtectionEnabled} onValue={value => change(key, value)} />)}
      </GridCreationFields>
    </Stack> : null}
    automation={shortSetup ? <Stack>
      <FormControlLabel label="Auto shift Grid around the average position price"
        control={<Switch checked={Boolean(config.shiftEnabled)} disabled={config.closingStrategy === 'SOURCE_PAIRS_V1'} onChange={event => change('shiftEnabled', event.target.checked)} />} />
      {config.closingStrategy === 'SOURCE_PAIRS_V1' ? <Typography variant="body2" color="text.secondary">Automatic shifting is unavailable for the “Source pairs” strategy: closing targets are tied to their own entries.</Typography> : null}
      <FormControlLabel label={replenishmentLabel}
        control={<Switch checked={Boolean(config.extraBuyEnabled)} onChange={event => change('extraBuyEnabled', event.target.checked)} />} />
      <Typography variant="caption" color="text.secondary">{shortReplenishmentHelp}</Typography>
    </Stack> : null}
    canCalculate={Boolean(data && setupMatches && validExitValues(config) && config.symbol.trim() && config.budget
      && config.leverage && config.stepPct && (shortSetup ? config.buyCells && config.sellCells : config.cellsPerSide))}
    onCalculate={() => action('quote')}
    canStart={Boolean(shown && quote?.workerOnline && !liveBlocked)}
    onStart={() => setConfirm('start')}
    actionError={<>
      {missingSetupFields.length ? <Alert severity="info">To calculate, fill in {missingSetupFields.join(', ')}.</Alert>
        : !shown && !busy && data && setupMatches && validExitValues(config) && !setupError
          ? <Typography variant="body2" color="text.secondary">First, click "Calculate grid". After successful calculation, launch will become available.</Typography> : null}
      {setupError ? <Alert severity="error" onClose={() => setSetupError('')}>
        <Typography variant="body2" fontWeight={700}>{setupError.split('\n')[0]}</Typography>
        {setupError.split('\n').slice(1).filter(Boolean).map((line, index) => <Typography key={index} variant="body2" sx={{mt:.75}}>{line}</Typography>)}
      </Alert> : null}
    </>}
    feedback={<>
      {loading || pending === 'quote' ? <Alert severity="info">{loading ? 'Loading the Grid state...' : 'Checking the parameters on the exchange...'}</Alert> : null}
      {pending === 'start' ? <Alert severity="info">Starting the grid…</Alert> : null}
      {quote && !quote.workerOnline ? <Alert severity="warning">The calculation is ready. Launch unavailable: the Grid trading service is offline.</Alert> : null}
      {liveBlocked ? <Alert severity="warning">To start, enable LIVE trading in the settings of your verified account.</Alert> : null}
      {error ? <EventNotice severity="error" action={<Button size="small" color="inherit" disabled={busy} onClick={load}>Repeat reconciliation</Button>}>{error}</EventNotice> : null}
    </>}
    result={shown ? <>
      <PlanValues plan={shown} />
      <GridPositionBuildFacts plan={shown} />
      {shown.feeSource === 'NATIVE' ? <Typography variant="caption" color="text.secondary">API fee rate: maker {number(Number(shown.makerFeeRate) * 100)}% · taker {number(Number(shown.takerFeeRate) * 100)}%.</Typography> : null}
      {shown.feeSource === 'EXECUTION_HISTORY_MAX' ? <Alert severity="info">Rates derived from actual account fills. Calculation: maker {number(Number(shown.makerFeeRate) * 100)}% and taker {number(Number(shown.takerFeeRate) * 100)}% — highest confirmed historical rates.</Alert> : null}
    </> : null}
  />, setupContainer) : null;
  return <>
    {!managedRun ? groups.filter(group => group.items.length).map(({ type, items }) => {
      const stopping = items.some(item => item.run.status === 'STOPPING');
      return <GridSessionCard key={type}
        activeCount={items.filter(item => item.run.status !== 'ERROR').length}
        scopeLabel={type === 'SHORT' ? 'SHORT Grid' : 'Neutral Grid'}
        disabled={sessionDisabled || busy || stopping} liveBlocked={liveBlocked} stopping={stopping}
        onAdd={() => onShowSetup(type)}
        onStop={() => { setStopTargets(items.map(item => item.run)); setConfirm('stop-all'); }} />;
    }) : null}
    {!managedRun && runItems.length ? <Stack spacing={2.5}>{runItems.map(item => <NeutralGridPanel key={item.run.id} exchange={exchange} tradingMode={tradingMode} managedRun={item} onRefresh={load} liveEntryEnabled={data?.liveEntryEnabled} />)}</Stack> : null}
    {!managedRun && lastStop ? <GridCompletionNotice accountId={accountId} run={lastStop}>
      {lastStop.symbol} · Completed: {exitReason(lastStop.protection_trigger)} · {new Date(lastStop.protection_trigger?.closedAtMs ?? lastStop.updated_at).toLocaleString('en-US')}. The orders have been canceled and the position is closed.
      {lastStop.protection_trigger?.reason === 'EMERGENCY_BROKEN_GRID' && lastStop.protection_trigger.explanation ? <><br />{lastStop.protection_trigger.explanation}</> : null}
      {lastStop.protection_trigger?.reason === 'LIQUIDATION' ? ` The exchange liquidated ${number(lastStop.protection_trigger.quantity)} ${lastStop.symbol.replace(/USDT$/,'')} at the average price of ${number(lastStop.protection_trigger.averagePrice)} USDT. The details are in the completed grids.` : ''}
    </GridCompletionNotice> : null}
    {!active && !showSetup && error ? <EventNotice severity="error" action={<Button size="small" color="inherit" disabled={busy} onClick={onRefresh || load}>Repeat reconciliation</Button>}>{error}</EventNotice> : null}
    {card}
    {setup}
    <GridCoinDialog section="PARAMETERS" symbol={run?.symbol} open={settings === 'PARAMETERS' && active} onClose={() => setSettings('')}>
      {active ? <PlanValues plan={run.plan} autoMarginEnabled={run.auto_margin_enabled} /> : null}
      {short ? <><GridPositionBuildFacts plan={run.plan} /><GridSettingsFacts facts={[[ 'Cycle/original limit', `${run.short_cycle_number + 1} / ${maxCycles ?? '∞'}` ]]} /></> : null}
      {short ? <>
        <FormControlLabel label="Auto shift Grid around the average position price"
          control={<Switch checked={Boolean(run.plan.config.shiftEnabled)} disabled={busy || run.status !== 'RUNNING' || run.plan.config.closingStrategy === 'SOURCE_PAIRS_V1'}
            onChange={event => action('short-shift', event.target.checked)} />} />
        <FormControlLabel label={replenishmentLabel}
          control={<Switch checked={Boolean(run.plan.config.extraBuyEnabled)} disabled={busy || run.status !== 'RUNNING'}
            onChange={event => action('short-extra-buy', event.target.checked)} />} />
        {busy || run.status !== 'RUNNING' ? <Typography variant="body2" color="text.secondary" role="status">{busy
          ? 'Wait for the current grid operation to complete.'
          : 'Automation is available only for a running SHORT Grid.'}</Typography> : null}
        {run.plan.config.closingStrategy === 'SOURCE_PAIRS_V1' ? <Typography variant="body2" color="text.secondary">Automatic shifting is unavailable for the “Source pairs” strategy: closing targets are tied to their own entries.</Typography> : null}
        <Typography variant="caption" color="text.secondary">{shortReplenishmentHelp}</Typography>
        {run.plan.config.extraBuyEnabled && run.short_reseed_state?.message ? <Alert severity={run.short_reseed_state.status === 'WAITING' ? 'warning' : 'info'}>{run.short_reseed_state.message}</Alert> : null}
        {['Buy', 'Sell'].map(side => state?.[`shift${side}`] ? <Alert key={side} severity="info">{side.toUpperCase()} · {state[`shift${side}`]}</Alert> : null)}
      </> : null}
      {active ? <Alert severity="info">
        The range, step and quantity are fixed at startup. The step accounts for exchange price rounding.
        {short ? `${gridSellStrategyLabel(run.plan.config.closingStrategy || 'POSITION_AVERAGE')} · ` : ''}Initial BUY / SELL: {short ? `${run.plan.centerIndex} + 1 TP` : run.plan.config.cellsPerSide} / {short ? run.plan.config.sellCells : run.plan.config.cellsPerSide}.
        {run.plan.pairClosePolicy === 'ACTUAL_SOURCE_STEP_V1' ? 'After a confirmed opening, its closing target is one step from the actual fill price. Initial lots with the same entry price have the same target.' : 'After a full fill, an opposite order is created at the other interval boundary.'}
      </Alert> : null}
    </GridCoinDialog>
    <Dialog open={short && settings === 'RESTORE'} onClose={busy ? undefined : () => setSettings('')} fullWidth maxWidth="sm">
      <DialogTitle>Restore Grid · {run?.symbol}</DialogTitle>
      <DialogContent dividers><Stack spacing={2}>
        <Typography>The grid uses the retained SHORT position, preserving the cycle number and existing TP/SL. Position size, available funds and distance to liquidation are checked first.</Typography>
        {restoreQuote ? <PlanValues plan={restoreQuote.plan} /> : null}
        {error ? <EventNotice severity="error">{error}</EventNotice> : null}
      </Stack></DialogContent>
      <DialogActions>
        <Button disabled={busy} onClick={() => setSettings('')}>Cancel</Button>
        <Button disabled={busy || run?.status !== 'POSITION_ONLY'} onClick={() => action('short-restore-quote')}>Calculate</Button>
        <Button variant="contained" disabled={busy || liveBlocked || !restoreQuote || run?.status !== 'POSITION_ONLY'}
          onClick={() => action('short-restore')}>Restore Grid</Button>
      </DialogActions>
    </Dialog>
    <GridCoinDialog section="MARGIN" symbol={run?.symbol} open={settings === 'MARGIN' && active} onClose={() => setSettings('')} busy={busy}>
      {settings === 'MARGIN' && active ? <GridMarginSettings returns={canManagePosition ? <GridMarginReturn key={run.status}
        api={api} symbol={run.symbol} neutralRunId={run.id} contextKey={JSON.stringify([run.id,run.snapshot?.position?.side,run.snapshot?.position?.size,run.snapshot?.position?.avgPrice,run.snapshot?.position?.leverage])} working={run.status === 'RUNNING'}
        disabled={busy || !(Number(run.snapshot?.position?.size) > 0)}
        applyDisabled={busy || liveBlocked || run.status === 'RUNNING'} onDone={onRefresh}
        {...(tradingMode === 'DEMO' ? { decimalInput: true } : {})} /> : null}>
        {/* Demo SHORT/Neutral return target accepts comma or dot (format only; no availability guard). */}
        <GridMarginAmount value={marginAmount} disabled={!canAddMargin}
          slotProps={{ htmlInput: { inputMode: 'decimal' } }} onChange={event => setMarginAmount(event.target.value)}>
          <Button variant="outlined" disabled={!canAddMargin || !validMargin}
            onClick={() => { setMarginRequestId(window.crypto.randomUUID()); setConfirm('add-margin'); }}>Add margin</Button>
        </GridMarginAmount>
        {error ? <EventNotice severity="error">{error}</EventNotice> : null}
      </GridMarginSettings> : null}
    </GridCoinDialog>
    <GridCoinDialog section="PROTECTION" symbol={run?.symbol} open={settings === 'PROTECTION' && active} onClose={() => setSettings('')} busy={busy}>
      {settings === 'PROTECTION' && active ? <GridProtectionSections protection={protectionDraft ? <>
        <GridSettingsFacts facts={[
          ['Current TP', run.cycle_native_tp_enabled && state?.nativeTakeProfit?.status === 'OPEN' ? `${number(state.nativeTakeProfit.price)} · exchange` : run.retained_tp_mode === 'NATIVE' ? number(state?.nativeTakeProfit?.price) : run.retained_tp_mode === 'PENDING' ? 'Reconciling exchange TP' : run.retained_tp_mode === 'NATIVE_ERROR' ? 'Unconfirmed' : state?.exitProtection && state.exitProtection.revision === run.protection_revision ? number(state.exitProtection.takeProfitPrice) : '—'],
          ['Current SL', state?.exitProtection && state.exitProtection.revision === run.protection_revision ? number(state.exitProtection.stopLossPrice) : '—'],
          ['Mark Price', number(state?.markPrice)],
          ['Liquidation', number(state?.position?.liqPrice)],
        ]} />
        <ExitProtectionInputs edgePolicy={gridTpEdgePolicy(run.plan)} values={protectionDraft} disabled={protectionLocked} short={short} tpFromLastBuy={run.plan.takeProfitReference === 'LAST_BUY'} cycleNativeTp={run.cycle_native_tp_enabled} nativeTp={separateNativeTpEditor(run)}
          change={(key, value) => setProtectionDraft(old => ({ ...old, [key]: value }))} />
        {run.status === 'POSITION_ONLY' ? <RetainedNativeTp api={api} run={run} onDone={onRefresh} /> : null}
        <GridProtectionPreview api={api} run={run} values={protectionDraft} orders={managedRun?.orders || []} />
        <Typography variant="caption" color="text.secondary">{separateNativeTpEditor(run) ? 'Changes in exchange TP are confirmed separately in the block above. Only SL is saved here.' : run.cycle_native_tp_enabled ? 'TP amends the exchange PostOnly order for the remaining quantity through a confirmed replacement. SL is monitored by CoinHelm.' : 'If the current Mark price has already reached the new level, the grid will begin stopping after you save.'}</Typography>
        <Box><Button variant="outlined" disabled={protectionLocked || !changedProtection || !validExitValues(gridProtectionPolicyValues(protectionDraft)) || !validPositionTpDraft(protectionDraft)}
          onClick={() => action('protection')}>{separateNativeTpEditor(run) ? 'Save SL' : 'Save TP/SL'}</Button></Box>
      </> : null} autoMargin={<GridAutoMarginSetting enabled={run.auto_margin_enabled}
        disabled={busy || !canManagePosition || run.auto_margin_revision == null}
        onChange={value => action('auto-margin', value)}>
        <EventNotice active={Boolean(autoMarginNotice)} noticeKey={`auto-margin:${run.id}`} severity="warning">{autoMarginNotice?.text}</EventNotice>
        {run.auto_margin_enabled && run.auto_margin_state?.message ? <Typography variant="body2" color="text.secondary">
          {autoMarginSettingsMessage(run.auto_margin_state)}
        </Typography> : null}
        {run.auto_margin_transfer?.status === 'CONFIRMED' ? <Typography variant="caption" display="block" sx={{ mt: 1 }}>
          Latest confirmed margin top-up: {marginAmountDisplay.format(run.auto_margin_transfer.amount_usdt)} USDT.
        </Typography> : null}
      </GridAutoMarginSetting>} /> : null}
      {short && run.status === 'RUNNING' ? <Stack direction="row" spacing={1} alignItems="flex-start">
        <GridCreationNumber label="SELL cells in a row without a closing BUY" value={streakDraft}
          inputProps={{ min: 1, step: 1 }} helperText="Any execution of a closing BUY resets the counter."
          disabled={busy} onValue={setStreakDraft} />
        <Button variant="outlined" disabled={busy || (streakDraft !== '' && (!Number.isInteger(Number(streakDraft)) || Number(streakDraft) <= 0))}
          onClick={() => action('short-sell-streak')}>Save</Button>
      </Stack> : null}
      {short && run.status === 'RUNNING' ? <Stack spacing={1} sx={{ mt: 2 }}>
        <FormControlLabel label="SELL grid exit protection" control={<Switch checked={profitExitDraft.enabled} disabled={busy}
          onChange={event => setProfitExitDraft(old => ({ ...old, enabled: event.target.checked }))} />} />
        <GridCreationNumber label="Profit buffer, % of budget" value={profitExitDraft.bufferPct} disabled={busy || !profitExitDraft.enabled}
          onValue={value => setProfitExitDraft(old => ({ ...old, bufferPct: value }))} />
        <Box><Button variant="outlined" disabled={busy || !Number.isFinite(Number(profitExitDraft.bufferPct)) || Number(profitExitDraft.bufferPct) < 0 || Number(profitExitDraft.bufferPct) > 100}
          onClick={() => action('short-profit-exit')}>Save protection</Button></Box>
        {run.short_profit_exit_state?.status ? <Typography variant="body2" color="text.secondary">
          {run.short_profit_exit_state.message || `Check Status ${run.short_profit_exit_state.status}`}
        </Typography> : null}
      </Stack> : null}
      {short && run.short_session_settings?.sessionProfitProtectionEnabled ? <GridSettingsFacts facts={[
        ['SHORT session profit, USDT', number(run.short_session_protection?.currentUsdt)],
        ['Peak profit, USDT', number(run.short_session_protection?.peakUsdt)],
        ['Protection level, USDT', number(run.short_session_protection?.floorUsdt)],
        ['Protection status', run.short_session_protection?.message || (run.short_session_protection?.armed ? 'Active' : 'Waiting for the threshold')],
      ]} /> : null}
      {error ? <EventNotice severity="error">{error}</EventNotice> : null}
    </GridCoinDialog>
    <Dialog open={infoOpen} onClose={() => setInfoOpen(false)} fullWidth maxWidth="sm">
      <DialogTitle>{short ? 'SHORT Grid' : 'Neutral grid'}</DialogTitle><DialogContent dividers><Stack spacing={2}>
        <Typography variant="body2">{short ? run.plan.pairClosePolicy === 'ACTUAL_SOURCE_STEP_V1' ? 'After a confirmed opening, its closing target is one step from the actual fill price. Initial lots with the same entry price have the same target.' : 'SELL opens or increases SHORT. BUY only reduces the position. After complete execution, the cell changes sides on the other boundary of the interval.' : run?.plan?.neutralInventoryPolicy === 'NEUTRAL_NET_PAIRS_V1' ? 'The grid starts flat. Every fill, including a partial fill, receives a close for its remaining quantity at the opposite interval boundary. A ReduceOnly close cannot reverse the position. Opposing entries wait for confirmed zero; then the symmetric grid is restored.' : 'BUY and SELL are placed on either side of the center without an initial Market purchase. Full execution of a cell creates a counter order on the other boundary of its interval. In One-way, a counter order reduces the current position and then can open the opposite one.'}</Typography>
        <Typography variant="body2">{short ? 'The range is fixed based on the first executed SELL. Enabled TP and SL continue to operate outside the range.' : 'Range is fixed. A movement in one direction can accumulate a losing LONG or SHORT position. When the price goes out of the range, new cells wait for a return, and the included TP and SL continue to operate.'}</Typography>
        <Alert severity="info">Grid and Calculator can work on different coins of the same account. One coin belongs to one strategy. The budgets of other grids are additionally deducted from the available funds.</Alert>
      </Stack></DialogContent><DialogActions><Button onClick={() => setInfoOpen(false)}>Close</Button></DialogActions>
    </Dialog>
    {active && ['stop', 'keep-position', 'restart-short'].includes(confirm) ? <GridSymbolActionDialog key={confirm}
      keepProtection={{
        hasTp: run.take_profit_pct != null || (short && run.plan.automaticTakeProfitPrice != null),
        tp: run.take_profit_pct != null ? `${number(run.take_profit_pct)}%${state?.exitProtection?.takeProfitPrice ? ` · ${formatPositionPrice(state.exitProtection.takeProfitPrice)} USDT` : ' · the level will appear after position reconciliation'}`
          : short && run.plan.automaticTakeProfitPrice != null ? `${formatPositionPrice(run.plan.automaticTakeProfitPrice)} USDT automatically` : 'Off',
        sl: run.stop_loss_pct != null ? `${number(run.stop_loss_pct)}%${state?.exitProtection?.stopLossPrice ? ` · ${formatPositionPrice(state.exitProtection.stopLossPrice)} USDT` : ' · the level will appear after position reconciliation'}` : 'Off',
      }}
      onEditProtection={() => { setConfirm(null); openSettings('PROTECTION'); }}
      kind={confirm === 'stop' ? 'STOP' : confirm === 'restart-short' ? 'RESTART' : 'KEEP'} symbol={run.symbol} quoteTarget={run.id}
      positionState={positionState} readQuote={api.quoteNeutralGridClose} busy={busy} disabled={closeBlocked} actionError={error}
      onCancel={() => setConfirm('')} onConfirm={() => action(confirm)} /> : null}
    {active && confirm === 'stop-when-flat' ? <ConfirmationDialog open
      title={`${stopWhenFlatTitle} · ${run.symbol}?`}
      description="The grid will continue to work until zero volume is confirmed. If there is no longer a position, we will immediately begin removing cells."
      details={['Profit and loss do not affect stopping. Existing TP and SL will continue to operate.',
        'If the order fills during cancellation, the remaining position stays open on the exchange.']}
      confirmLabel="Enable delayed stop" confirmColor="warning" busy={busy}
      confirmDisabled={run.status !== 'RUNNING' || stopWhenFlat} actionError={error}
      onCancel={() => setConfirm('')} onConfirm={() => action('stop-when-flat', true)} /> : null}
    {active && confirm === 'short-sell-pause' ? <ConfirmationDialog open
      title={`${manualSellPause ? 'Resume' : 'Suspend'} SELL · ${run.symbol}?`}
      description={manualSellPause ? 'Opening SELL orders will continue to work after reconciliation of cancellations and checks.' : 'Opening SELL orders will be canceled. Closing BUY orders and TP/SL will remain active.'}
      confirmLabel={manualSellPause ? 'Resume SELL' : 'Pause SELL'} busy={busy}
      actionError={error} onCancel={() => setConfirm('')} onConfirm={() => action('short-sell-pause', !manualSellPause)} /> : null}
    <ConfirmationDialog open={['start', 'stop-all', 'add-margin'].includes(confirm)} title={confirm === 'stop-all' ? 'Stop Grid session?' : confirm === 'start' ? `Run ${shortSetup ? 'SHORT Grid' : 'neutral Grid'} on ${environment}?` : confirm === 'add-margin' ? 'Add margin?' : ''}
      description={confirm === 'stop-all' ? `We will cancel orders and close the positions of the selected grids: ${stopTargets.map(item => item.symbol).join(', ')}.` : confirm === 'start' ? `${config.symbol} · budget ${shown?.budget} USDT · ${shown?.leverage}× · ${live ? 'Live account' : 'Demo account'}. ${shortSetup ? `Initial SELL ${shown?.config.entryPrice ? `Limit PostOnly at ${number(shown.config.entryPrice)} USDT` : 'at market'}.` : 'The grid starts without a position.'}` : confirm === 'add-margin' ? `${run?.symbol} · ${number(marginAmount.replace(',', '.'))} USDT from available account funds.` : ''}
      details={confirm === 'start' ? ['Other Grid strategies and Calculator can run on different coins. Budgets of active grids are additionally deducted from available funds.', shortSetup ? 'Cell orders are placed after the initial SELL is confirmed as fully filled. TP for the remaining quantity is placed on the exchange as PostOnly; SL is monitored by CoinHelm.' : 'Range and volume parameters are fixed at startup.', `Take Profit · ${shortSetup && shown?.takeProfitPrice ? `${formatPositionPrice(shown.takeProfitPrice)} USDT${shown.config.takeProfitPct == null ? ' · automatically' : ''}` : gridTpEdgePolicy(shown) ? `${number(shown?.config.takeProfitPct ?? 0.5)}% from the last closing order` : shown?.config.takeProfitPct ? `${number(shown.config.takeProfitPct)}%` : 'disabled'}. Stop Loss · ${shown?.config.stopLossPct ? `${number(shown.config.stopLossPct)}%` : 'disabled'}.`, shown?.autoMarginEnabled ? autoMarginHelp : 'Automatic margin top-up is disabled.'] : []}
      confirmLabel={confirm === 'start' ? `Run on ${environment}` : confirm === 'add-margin' ? 'Add margin' : 'Stop and close'} confirmColor={['start', 'add-margin'].includes(confirm) ? 'success' : confirm === 'keep-position' ? 'warning' : 'error'} busy={busy}
      confirmDisabled={confirm === 'stop-all' && (sessionDisabled || sessionStopping) || confirm === 'start' && sessionDisabled}
      actionError={confirm === 'start' ? setupError : undefined}
      onCancel={() => setConfirm('')} onConfirm={() => action(confirm)} />
  </>;
}
