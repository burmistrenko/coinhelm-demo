import { replenishmentLabel, longReplenishmentHelp } from '../gridReplenishment';
import FormControlLabel from '../../../components/ControlLabel';
import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { Alert, Stack, Typography, Switch,  } from '@mui/material';
import { useAccount } from '../../../app/AccountContext';
import { saveGridAutomation } from '../gridAutomationSave';
import { gridShiftDisplayState } from '../gridShiftDisplayState';
import { GRID_AUTOMATION_SOURCE_PAIRS, GRID_AUTOMATION_VALUES_MISSING, gridAutomationBlockedReason, gridAutomationControlsLoaded } from '../gridAutoMarginPolicy.js';

// Existing stale-cycle text (same wording as the save path); reused, not a new message.
const CONFIRMATION_STALE_MESSAGE = 'The cycle or settings have changed. Update your card.';
const controls = [['shift', "Shift cells around the position's average entry price"], ['extra_sell', replenishmentLabel]];

// Demo only: the LATEST admission of an explicit automation change, re-evaluated at click time and
// before every busy-retry attempt. `latest` is the render-time ref of the current props; `base` is what the
// handler's own render showed (scope, effective revision, row). Any difference in account/run/coin/generation/
// revision/status, an operation lock (disabled/readOnly), the parent's readiness reason, the server fact or the
// shared current row (when the parent supplies `latestRow`) refuses. '' = admissible. Never used outside Demo.
function demoAutomationReason(latest, base, control) {
  if (!latest || latest.scope !== base.scope || latest.revision !== base.revision) return CONFIRMATION_STALE_MESSAGE;
  if (latest.readOnly || latest.disabled) return CONFIRMATION_STALE_MESSAGE;
  if (latest.blockedReason) return latest.blockedReason;
  const reviewed = base.row;
  const own = gridAutomationBlockedReason('DEMO', latest.row, { reviewed, control });
  if (own) return own;
  if (latest.latestRow) {
    let shared = null;
    try { shared = latest.latestRow(latest.row); } catch { shared = null; }
    return gridAutomationBlockedReason('DEMO', shared, { reviewed, control });
  }
  return '';
}

export function GridAutomationSwitches({ values, disabled, shiftDisabled, disabledReason, onChange }) {
  return <Stack spacing={1}>
    {controls.map(([key, label]) => <FormControlLabel key={key} label={label} control={
      <Switch checked={values?.[key] === true} disabled={disabled || (key === 'shift' && shiftDisabled)}
        onChange={(event) => onChange(key, event.target.checked)} />
    } />)}
    {disabledReason ? <Typography variant="body2" color="text.secondary" role="status">{disabledReason}</Typography> : null}
  </Stack>;
}

// `readOnly` (optional, Demo protection window): switches view-only, and change() re-checks
// the latest value so a handler captured earlier sends nothing. The window shows the explanation, so no
// local busy text is implied. Default false: existing callers and `disabled` semantics are unchanged.
// `onConfirmedAutomation` (optional, Demo): called with the captured operation context and the
// EXACT server result of a confirmed save, before "Saved" is shown, so the parent can apply the accepted
// setting to its authoritative row. Latest-ref: a handler captured earlier calls the current callback, and
// only while the scope of the operation is still current. "Saved" follows only a returned 'APPLIED' or
// 'CURRENT'; REJECTED, any other return or a throw shows the existing stale-cycle warning instead.
// Absent (Live/default): behaviour unchanged.
// optional, Demo only: `tradingMode === 'DEMO'` enables the Demo admission: `blockedReason` (the
// parent's latest readiness reason for THIS coin), the server fact on the row, loaded strict-boolean controls,
// RUNNING, unchanged generation/revision and, with `latestRow` (getter of the parent's shared current row), the
// shared row too. change() and every busy retry re-check the LATEST values, so a handler captured before a block
// or a status/value change sends nothing; recovery needs a fresh explicit gesture. Default (undefined): unchanged.
// optional, Demo only: `request` = this coin's entry of the workspace's shared automation original-save
// controller ({ blocked, recovery, save(row, control, enabled, { active }) }). When given (Demo), an explicit change
// is handed to `request.save` (durable original identity; the existing busy-only retry wraps that identified PUT
// with the same LATEST `active` predicate) instead of the direct save; both switches stay read-only while this
// coin's original is unresolved (status/check/seal are shown by the parent with the shared recovery). "Saved"
// follows only the controller's verified result (fresh current read) and the unchanged parent status.
// Absent (Live/default): behaviour unchanged.
export default function GridAutomationControls({ row, disabled, readOnly = false, onConfirmedAutomation, tradingMode, blockedReason = '', latestRow, request }) {
  const { api, accountId } = useAccount();
  const demo = tradingMode === 'DEMO';
  const readOnlyRef = useRef(false); readOnlyRef.current = Boolean(readOnly);
  const confirmedRef = useRef(null); confirmedRef.current = onConfirmedAutomation;
  // latest controller entry (Demo only); a handler captured earlier re-checks it.
  const requestRef = useRef(null); requestRef.current = demo && request && typeof request.save === 'function' ? request : null;
  const [saved, setSaved] = useState(null);
  const [pending, setPending] = useState(null);
  const inflight = useRef(null);
  const currentScope = useRef(null);
  const [error, setError] = useState('');
  const scope = `${accountId}:${row.run_id}:${row.symbol}:${row.cycle_generation}`;
  currentScope.current = scope;
  useEffect(() => { currentScope.current = scope; setSaved(null); setError(''); return () => { if (currentScope.current === scope) currentScope.current = null; }; }, [scope]);
  const revision = Math.max(row.automation_revision ?? -1, (saved?.scope === scope ? saved.revision : -1));
  const values = saved?.scope === scope && saved.revision >= (row.automation_revision ?? -1)
    ? saved.values : row.automation_controls;
  // render-time latest props (Demo admission re-checks these, never the handler's closure).
  const latestRef = useRef(null);
  latestRef.current = { scope, row, revision, values, disabled: Boolean(disabled), readOnly: Boolean(readOnly),
    blockedReason: typeof blockedReason === 'string' ? blockedReason : '',
    latestRow: typeof latestRow === 'function' ? latestRow : null };
  if (row.status !== 'RUNNING') return null;
  async function change(control, enabled) {
    // Claim synchronously: multiple events before React renders still send once.
    if (readOnlyRef.current || inflight.current || !values || values[control] === enabled) return;
    const base = { scope, revision, row };
    // Demo: the LATEST controller entry; an unresolved original of this coin blocks both switches.
    const identified = demo ? requestRef.current : null;
    if (demo) {
      // the LATEST admission, not the visual disabled state of the handler's render.
      if (demoAutomationReason(latestRef.current, base, control)) return;
      if (!gridAutomationControlsLoaded(latestRef.current.values) || latestRef.current.values[control] === enabled) return;
      if (identified?.blocked) return;
    }
    const operation = { scope, control, enabled };
    const context = { accountId, runId: row.run_id, symbol: row.symbol, cycleGeneration: row.cycle_generation,
      baseRevision: revision, control, enabled };
    inflight.current = operation;
    setPending(operation); setError('');
    // Live/default: unchanged scope-only predicate. Demo: every (busy-retry) attempt also re-checks the latest
    // admission, so after an account/coin/generation/status/readiness change the original never writes.
    const active = demo
      ? () => currentScope.current === scope && !readOnlyRef.current && !demoAutomationReason(latestRef.current, base, control)
      : () => currentScope.current === scope;
    try {
      let result;
      if (identified) {
        // Demo: one durable original via the parent controller. Only a verified legacy-shaped result
        // (fresh current read) continues; false/null = proved not saved / unresolved (the controller already
        // reported it and keeps this coin's switches blocked while unresolved). Never resent from here.
        result = await identified.save(row, control, enabled, { active });
        if (!result || typeof result !== 'object' || !Number.isSafeInteger(result.automation_revision)) return;
      } else {
        result = await saveGridAutomation(api, { symbol: row.symbol, control, enabled,
          cycleGeneration: row.cycle_generation, revision }, active);
      }
      if (currentScope.current === scope && typeof confirmedRef.current === 'function') {
        // Demo: the parent's authoritative status decides. Only APPLIED/CURRENT may show
        // "Saved"; a refusal, a non-status return or a throw keeps the regular state read authoritative.
        let status = null;
        try { status = confirmedRef.current({ ...context, result }); } catch { status = null; }
        if (currentScope.current !== scope) return;
        if (status !== 'APPLIED' && status !== 'CURRENT') { setError(CONFIRMATION_STALE_MESSAGE); return; }
      }
      if (currentScope.current === scope) setSaved({ scope, revision: result.automation_revision,
        values: result.automation_controls, control, enabled });
    } catch (e) { if (currentScope.current === scope) setError(e.message); }
    finally { inflight.current = null; setPending(null); }
  }
  const shiftState = saved?.scope === scope && saved.revision > (row.automation_revision ?? -1)
    ? null : gridShiftDisplayState(row);
  const shiftStatus = !values?.shift
    ? { severity: 'info', title: 'Auto shift is off', detail: 'New order shifts have stopped. Previously submitted changes still require exchange confirmation.' }
    : ({
      READY: { severity: 'info', title: 'Order ladder checked; starting the shift' },
      MOVING: { severity: 'info', title: 'Moving grid cells' },
      VERIFYING: { severity: 'info', title: 'We are waiting for exchange confirmation' },
      WAITING: { severity: 'warning', title: 'Auto shift is on · waiting' },
      ALIGNED: { severity: 'success', title: 'Order ladder aligned · auto shift enabled' },
    }[shiftState?.status] || { severity: 'info', title: 'Autoshift enabled · awaiting verification',
      detail: 'The bot checks prices, funds and limits before moving orders. Enabling this does not confirm that orders have moved.' });
  // Demo only: readiness of this coin (parent reason or row fact/status/loaded controls) and the
  // shift-only SOURCE_PAIRS explanation. Live/default: '' and the unchanged legacy chain below.
  const valuesShown = demo ? gridAutomationControlsLoaded(values) : Boolean(values);
  const demoReason = demo ? ((typeof blockedReason === 'string' && blockedReason) || gridAutomationBlockedReason('DEMO', row)) : '';
  const sourcePairsReason = demo && row.sell_strategy === 'SOURCE_PAIRS_V1' ? GRID_AUTOMATION_SOURCE_PAIRS : '';
  // Demo: an unresolved original of THIS coin keeps both switches read-only (existing own-pending text).
  const unresolved = Boolean(demo && requestRef.current?.blocked);
  const legacyReason = pending || unresolved ? 'Wait for the automation setting to finish saving.'
    : disabled ? 'Wait for the current grid operation to complete.'
    : !values ? GRID_AUTOMATION_VALUES_MISSING : '';
  const switchesReason = !demo ? legacyReason
    : (pending || unresolved || disabled ? legacyReason : readOnly ? ''
      : demoReason || (!valuesShown ? GRID_AUTOMATION_VALUES_MISSING : sourcePairsReason));
  return <Stack spacing={1} sx={{ mt: 2 }}>
    <Typography fontWeight={800}>Grid automation</Typography>
    <GridAutomationSwitches values={values} shiftDisabled={row.sell_strategy === 'SOURCE_PAIRS_V1'} disabled={disabled || readOnly || Boolean(pending) || unresolved || !valuesShown || Boolean(demoReason)}
      disabledReason={switchesReason}
      onChange={change} />
    <Stack spacing={1} role="status" aria-live="polite" aria-atomic="true" aria-busy={Boolean(pending)}>
      {pending ? <Alert severity="info">Waiting for the operation to finish before saving the setting{pending.scope === scope
        ? `: ${pending.control === 'shift' ? 'auto shift' : 'cell restoration'} — ${pending.enabled ? 'enabling' : 'disabling'}` : ''}…</Alert> : null}
      {!pending && saved?.scope === scope && saved.revision >= (row.automation_revision ?? -1)
        ? <Alert severity="success">Saved: {saved.control === 'shift' ? 'auto shift' : 'cell restoration'} {saved.enabled ? 'enabled' : 'disabled'}.</Alert> : null}
      {valuesShown ? <Alert severity={shiftStatus.severity}>
        <Typography variant="body2" fontWeight={700}>{shiftStatus.title}</Typography>
        <Typography variant="body2">{shiftStatus.detail || shiftState?.message}</Typography>
      </Alert> : null}
    </Stack>
    <Typography variant="caption" color="text.secondary">Shutting down stops new background activity. Placed orders remain at current prices. The regular Grid continues to work.</Typography>
    <Typography variant="caption" color="text.secondary">Shift aligns BUY and SELL from the position average using the original Grid step and is unavailable in paired mode. Enabling it may change manually set prices; pencil editing is locked.</Typography>
    <Typography variant="caption" color="text.secondary">{longReplenishmentHelp}</Typography>
    {error ? <EventNotice severity="warning">{error}</EventNotice> : null}
  </Stack>;
}
