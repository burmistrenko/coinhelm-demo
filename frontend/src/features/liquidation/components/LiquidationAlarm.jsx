import FormControlLabel from '../../../components/ControlLabel';
import { Box, Button, Stack, Switch, Tooltip, Typography, IconButton } from '@mui/material';
import NotificationsActiveOutlinedIcon from '@mui/icons-material/NotificationsActiveOutlined';
import NotificationsOffOutlinedIcon from '@mui/icons-material/NotificationsOffOutlined';
import { isLiquidationWarning, LIQUIDATION_WARNING_DISTANCE_PCT } from '../../dashboard/dashboardDisplay';
import { useAccount } from '../../../app/AccountContext';
import { useLiquidationAlarm } from './LiquidationAlarmProvider';

export default function LiquidationAlarm({ positions = [], compact = false }) {
  const { accountId } = useAccount();
  const { monitor, state } = useLiquidationAlarm();
  const accountState = state[accountId] || {};
  const enabled = Boolean(accountState.enabled);
  const error = accountState.error || '';
  const danger = (accountState.positions || positions).some(isLiquidationWarning);
  const toggle = (_event, checked) => checked ? monitor.enable(accountId, compact ? undefined : positions) : monitor.disable(accountId);
  const description = 'Enabling sound plays a test. The alarm repeats every 30 seconds when the distance to liquidation is ≤ 3%. It works across application tabs and keeps monitoring enabled accounts. Keep CoinHelm open and the computer awake. Enable sound again after a full page reload.';
  if (compact) return <Tooltip title={enabled ? 'Liquidation alarm enabled · works across all tabs' : 'Enable liquidation alarm'}><IconButton aria-label={enabled ? 'Disable liquidation alarm' : 'Enable liquidation alarm'} color={enabled ? (danger ? 'error' : 'primary') : 'inherit'} onClick={() => toggle(null, !enabled)}>{enabled ? <NotificationsActiveOutlinedIcon /> : <NotificationsOffOutlinedIcon />}</IconButton></Tooltip>;

  return <Box sx={{ textAlign: 'right' }}>
    <Tooltip title={description}>
      <FormControlLabel sx={{ m: 0, gap: 0.5 }} labelPlacement="start" control={<Switch size="small" checked={enabled} onChange={toggle} />} label={
        <Stack direction="row" spacing={0.75} alignItems="center" justifyContent="flex-end" color={enabled && danger ? 'error.main' : 'text.secondary'}>
          {enabled ? <NotificationsActiveOutlinedIcon fontSize="small" /> : <NotificationsOffOutlinedIcon fontSize="small" />}
          <Typography variant="body2">Audible alarm when distance to liquidation ≤ {LIQUIDATION_WARNING_DISTANCE_PCT}%</Typography>
        </Stack>
      } />
    </Tooltip>
    {enabled ? <Typography variant="caption" color={danger ? 'error.main' : 'text.secondary'} sx={{ display: 'block' }}>{danger ? 'Warning! Liquidation risk! · every 30 seconds' : 'Enabled · repeat every 30 seconds · works on all tabs'}</Typography> : null}
    {error ? <Typography role="alert" variant="caption" color="error.main" sx={{ display: 'block' }}>{error}</Typography> : null}
  </Box>;
}
