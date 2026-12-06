import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Stack, TextField, Typography } from '@mui/material';
import { useAccount } from '../../../app/AccountContext';
import GridSettingRecovery from './GridSettingRecovery';

// `readOnly` (optional, Demo protection window): view-only like `disabled`, and save() also
// re-checks the latest value, so a handler captured before the switch sends nothing. Default false:
// existing callers (setup draft, other screens) and `disabled` semantics are unchanged.
// `blockedReason` (optional, Demo only): server availability of a save for this coin (pending
// command/STOP_ALL/stop flag/run or coin status/ownership). Non-empty: field and Save are read-only with that
// existing explanation; save() re-checks the LATEST value in a ref, so a handler captured before the block sends
// nothing. Recovery is a fresh explicit Save (no automatic write); the typed draft is kept. Default '' (Live,
// setup draft, other callers): no effect.
// `request` + `onSave` (optional, Demo only): this coin's entry of the shared durable-original
// controller ({ blocked, recovery, check, seal }) and the parent save callback (row, limit) -> legacy-shaped
// verified result | false | null. With `request`, Save goes ONLY through `onSave` (never a direct PUT); while
// this coin's original is unresolved the field and Save are read-only and the shared recovery status/actions
// are shown (also when the coin is no longer RUNNING, input still hidden). "Setting saved" is shown only
// for a result verified against the fresh current row and only while the row still shows exactly that revision
// and limit. Default null (Live, setup draft, other callers): exact prior behaviour.
export default function GridBuyStreakControl({ row, draft, onChange, disabled, readOnly = false, blockedReason = '', request = null, onSave = null }) {
  const { api, accountId } = useAccount();
  const readOnlyRef = useRef(false); readOnlyRef.current = Boolean(readOnly);
  const blocked = row ? String(blockedReason || '') : '';
  const blockedRef = useRef(''); blockedRef.current = blocked;
  const demoRequest = row ? request : null;
  const requestRef = useRef(null); requestRef.current = demoRequest;
  const onSaveRef = useRef(null); onSaveRef.current = onSave;
  const unresolved = Boolean(demoRequest?.blocked);
  const scope = `${accountId}:${row?.run_id}:${row?.symbol}:${row?.cycle_generation}`;
  const [value, setValue] = useState(row?.buy_streak_limit ?? '');
  const [saved, setSaved] = useState(null);
  const [confirmed, setConfirmed] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const inflight = useRef(null);
  const current = useRef(scope); current.current = scope;
  useEffect(() => { inflight.current = null; setPending(false); setValue(row?.buy_streak_limit ?? ''); setSaved(null); setConfirmed(null); setError(''); }, [scope]);
  useEffect(() => { setValue(row?.buy_streak_limit ?? ''); setSaved(null); }, [row?.buy_streak_revision]);
  const raw = row ? value : draft?.buyStreakLimit ?? '';
  const valid = raw === '' || (Number.isInteger(Number(raw)) && Number(raw) > 0 && Number(raw) <= 2147483647);
  async function save() {
    if (readOnlyRef.current || blockedRef.current || inflight.current || !valid) return;
    if (requestRef.current) {
      // Demo: one explicit intent through the parent/shared controller; synchronous duplicate guard
      // (inflight) plus the latest unresolved-original check. Never a direct PUT, never resent.
      if (requestRef.current.blocked || typeof onSaveRef.current !== 'function') return;
      const limit = raw === '' ? null : Number(raw);
      const operation = { scope }; inflight.current = operation; setPending(true); setError(''); setConfirmed(null);
      try {
        const result = await onSaveRef.current(row, limit);
        if (current.current === scope && result && typeof result === 'object' && result.buy_streak_limit === limit
          && Number.isSafeInteger(result.buy_streak_revision)) {
          setConfirmed({ revision: result.buy_streak_revision, limit, generation: String(row.cycle_generation) });
        }
      } catch { /* the shared controller keeps the original and reports through the page notice */ }
      finally { if (inflight.current === operation) { inflight.current = null; if (current.current === scope) setPending(false); } }
      return;
    }
    const operation = { scope }; inflight.current = operation; setPending(true); setError('');
    try {
      const result = await api.setGridBuyStreakPolicy({ symbol: row.symbol,
        cycleGeneration: row.cycle_generation, revision: saved?.revision ?? row.buy_streak_revision,
        limit: raw === '' ? null : Number(raw) });
      if (current.current === scope) setSaved({ revision: result.buy_streak_revision, limit: result.buy_streak_limit });
    } catch (e) { if (current.current === scope) setError(e.message); }
    finally { if (inflight.current === operation) { inflight.current = null; if (current.current === scope) setPending(false); } }
  }
  const recovery = demoRequest?.recovery ? <GridSettingRecovery recovery={demoRequest.recovery} onCheck={demoRequest.check} onSeal={demoRequest.seal} /> : null;
  if (row && row.status !== 'RUNNING') return recovery ? <Box sx={{ mt: 2, mb: 2 }}>{recovery}</Box> : null;
  const state = row?.buy_streak_state;
  // Demo: only a verified result that the LATEST row still shows exactly (same generation, revision, limit).
  const demoConfirmed = Boolean(demoRequest && !unresolved && confirmed && row.buy_streak_revision === confirmed.revision
    && row.buy_streak_limit === confirmed.limit && String(row.cycle_generation) === confirmed.generation);
  const shownSaved = demoRequest ? (demoConfirmed ? confirmed : null) : (row && saved && 'limit' in saved ? saved : null);
  return <Box sx={{ mt: 2, mb: 2 }}>
    <Typography fontWeight={800}>BUY pause after purchases without selling</Typography>
    {recovery}
    <Stack direction="row" spacing={1} alignItems="flex-start" sx={{ mt: 1 }}>
      <TextField size="small" type="number" label="BUY cells in a row without selling" value={raw}
        placeholder="For example, 5" error={!valid} disabled={disabled || readOnly || Boolean(blocked) || pending || unresolved}
        helperText={valid ? 'Empty field - protection is disabled' : 'Enter a positive integer'}
        inputProps={{ min: 1, step: 1 }} onChange={(event) => {
          if (row) {
            if (requestRef.current?.blocked) return; // own edits blocked while the original is unresolved
            setValue(event.target.value); setSaved(saved ? { revision: saved.revision } : null); setConfirmed(null);
          }
          else onChange(event.target.value === '' ? null : Number(event.target.value));
        }} />
      {row ? <Button variant="outlined" disabled={disabled || readOnly || Boolean(blocked) || pending || unresolved || !valid} onClick={save}>{pending ? 'Saving…' : 'Save'}</Button> : null}
    </Stack>
    {blocked ? <Alert severity="info" sx={{ mt: 1 }}>{blocked}</Alert> : null}
    <Typography variant="caption" display="block" color="text.secondary">After the specified number of fully filled ordinary BUY cells without a sale, the remaining BUY orders are canceled. SELL and TP/SL remain active. The first sale, including a partial fill, resets the counter and restores BUY orders subject to the existing checks. A manual pause remains in effect. The initial entry and Extra BUY do not count; counting starts when protection is enabled.</Typography>
    {shownSaved ? <Alert severity="success" sx={{ mt: 1 }}>Setting saved. {shownSaved.limit ? 'The bot will apply protection the next time it checks.' : 'Protection is disabled. The bot will check whether BUY orders can be restored; the manual pause remains in effect.'}</Alert> : null}
    {row?.buy_streak_limit && state ? <Typography variant="body2" sx={{ mt: 1 }} role="status">Bought without a sale: {state.count ?? 0} / {row.buy_streak_limit}. {row.buy_pause_origin === 'STREAK' ? (row.buy_pause_state === 'PAUSED' ? 'BUY is paused by protection.' : 'Stopping BUY orders and confirming cancellation.') : 'Protection is monitoring BUY activity.'}</Typography> : null}
    {state?.error ? <EventNotice severity="warning" sx={{ mt: 1 }}>{state.error}</EventNotice> : null}
    {error ? <EventNotice severity="error" sx={{ mt: 1 }}>{error}</EventNotice> : null}
  </Box>;
}
