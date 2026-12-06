import { createContext, useContext, useEffect, useState } from 'react';
import { EventNotice } from '../../../components/FloatingNotice';
import { useAccount } from '../../../app/AccountContext';
import { createAccountApi } from '../../../api/client';
import { COIN_STARTED_EVENT } from '../liquidationReminder';
import { Button, Stack, Typography } from '@mui/material';
import FloatingNotice from '../../../components/FloatingNotice';
import { createLiquidationMonitor } from '../liquidationMonitor';

const LiquidationAlarmContext = createContext(null);
export const useLiquidationAlarm = () => useContext(LiquidationAlarmContext);

export default function LiquidationAlarmProvider({ children }) {
  const { accounts, accountId, loading } = useAccount();
  const [monitor] = useState(() => createLiquidationMonitor({ reminderStorage: (() => { try { return window.localStorage; } catch { return undefined; } })(), fetchPositions: id => createAccountApi(id).getDashboardPositions(id) }));
  const [state, setState] = useState(monitor.getSnapshot);
  useEffect(() => {
    monitor.activate();
    setState(monitor.getSnapshot());
    const unsubscribe = monitor.subscribe(setState);
    const timer = window.setInterval(() => { void monitor.poll(); }, 3000);
    return () => { window.clearInterval(timer); unsubscribe(); monitor.dispose(); };
  }, [monitor]);
  useEffect(() => { if (!loading) monitor.removeMissing(accounts.map(account => account.id)); }, [accounts, loading, monitor]);
  useEffect(() => { monitor.watch(accountId); }, [accountId, monitor]);
  useEffect(() => {
    const started = event => { const { accountId: id, symbol, eventId } = event.detail || {}; monitor.coinStarted(id, symbol, eventId); };
    window.addEventListener(COIN_STARTED_EVENT, started);
    return () => window.removeEventListener(COIN_STARTED_EVENT, started);
  }, [monitor]);
  return <LiquidationAlarmContext.Provider value={{ monitor, state }}>{children}</LiquidationAlarmContext.Provider>;
}

export function LiquidationMonitorErrors() {
  const { monitor, state } = useLiquidationAlarm();
  const { accounts } = useAccount();
  const failures = Object.entries(state).filter(([, row]) => row.error);
  return <>{Object.entries(state).map(([id, row]) => <FloatingNotice key={id}
    noticeKey={`sound-reminder:${id}:${row.reminder?.id ?? ''}`} onClose={() => monitor.dismissReminder(id)}
    notice={!row.enabled && row.reminder ? {severity: 'warning', text: <Stack direction={{xs:'column',sm:'row'}} spacing={1} alignItems={{sm:'center'}}>
      <Typography variant="body2">{accounts.find(account => account.id === id)?.title} · {row.reminder.symbols.join(', ')}. {row.reminder.reason === 'NEAR' ? 'Distance to liquidation is 3.5% or less.' : 'Coin launch.'} Don't forget to turn on the sound - the signal about approaching liquidation is now turned off.</Typography>
      <Button color="inherit" variant="outlined" size="small" sx={{flexShrink:0}} onClick={() => monitor.enable(id)}>Unmute</Button>
    </Stack>} : null} />)}<EventNotice active={failures.length > 0} severity="warning">{failures.map(([id, row]) => <div key={id}>Liquidation alarm · {accounts.find(account => account.id === id)?.title || 'Account'}: {row.error} {row.enabled ? 'Sound is enabled; up-to-date position data is temporarily unavailable.' : 'Turn the sound back on.'}</div>)}</EventNotice></>;
}
