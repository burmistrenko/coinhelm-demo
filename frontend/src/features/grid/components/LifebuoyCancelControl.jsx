import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack } from '@mui/material';
import { createAccountApi } from '../../../api/client';
import { lifebuoyCancelLabel, lifebuoyFinal } from '../gridLifebuoy';

// Every request stays on the account and pair explicitly shown in the report.
export default function LifebuoyCancelControl({ pair }) {
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const version = useRef(0);
  const scope = `${pair?.accountId}:${pair?.pairId}`;
  useEffect(() => {
    version.current += 1; setConfirm(false); setResult(null); setError(''); setBusy(false);
    return () => { version.current += 1; };
  }, [scope]);
  const pending = result?.cancelRequested && !lifebuoyFinal(result.status);
  useEffect(() => {
    if (!pending) return undefined;
    const v = version.current;
    let timer;
    let cancelled = false;
    const refresh = async () => {
      try {
        const value = await createAccountApi(pair.accountId).getGridLifebuoy(pair.pairId);
        if (!cancelled && version.current === v) { setResult(value); setError(''); }
      } catch (e) { if (!cancelled && version.current === v) setError(e.message); }
      if (!cancelled) timer = setTimeout(refresh, 2000);
    };
    timer = setTimeout(refresh, 2000);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [pending, scope]);
  if (!pair?.accountId || !pair?.pairId) return null;
  const final = lifebuoyFinal(result?.status || pair.workflowStatus);
  if (final && !result) return null;
  async function cancel() {
    const v = version.current;
    setConfirm(false); setBusy(true); setError('');
    // An unknown response remains read-reconciled on the exact same identity.
    setResult({ status: pair.workflowStatus, cancelRequested: true });
    try {
      const value = await createAccountApi(pair.accountId).cancelGridLifebuoy(pair.pairId);
      if (version.current === v) setResult(value);
    } catch (e) { if (version.current === v) setError(`${e.message} Check the status of the selected pair.`); }
    finally { if (version.current === v) setBusy(false); }
  }
  return <Stack spacing={1}>
    {!final && <Button color="warning" variant="outlined" disabled={busy || pending || pair.cancelRequested} onClick={() => setConfirm(true)}>
      {pending || pair.cancelRequested ? 'Cancelling · waiting for exchange confirmation' : lifebuoyCancelLabel(result?.status || pair.workflowStatus)}
    </Button>}
    {result?.message && <EventNotice severity="info">{result.message}</EventNotice>}
    {error && <EventNotice severity="error">{error}</EventNotice>}
    <Dialog open={confirm} onClose={() => setConfirm(false)}>
      <DialogTitle>{lifebuoyCancelLabel(result?.status || pair.workflowStatus)} · {pair.symbol}?</DialogTitle>
      <DialogContent>{pair.accountTitle} · {pair.exchange}. Cancel only the selected pair’s remaining orders: an unfilled BUY or an existing SELL. For a partially filled order, cancel its unfilled remainder. Purchased coins and added margin remain in the position under the overall TP/SL. No market close or new buy is submitted. Other pairs are unchanged.</DialogContent>
      <DialogActions><Button onClick={() => setConfirm(false)}>Back</Button><Button color="warning" onClick={cancel}>{lifebuoyCancelLabel(result?.status || pair.workflowStatus)}</Button></DialogActions>
    </Dialog>
  </Stack>;
}
