// Demo only: shared status of an unresolved original per-coin SETTING save (auto-margin and
// downside protection). Same pattern as the TP/SL recovery alert (MUI Alert with inherit-colour
// small action buttons). Text states the situation; colour is not the only cue. Actions are a read-only
// lookup and an explicit seal; nothing here resends the save. Stateless (no hooks).
import { Alert, Button, Stack } from '@mui/material';
import { SETTING_REQUEST_CHECK_LABEL, SETTING_REQUEST_SEAL_LABEL } from '../gridSettingRequest.js';

export default function GridSettingRecovery({ recovery, onCheck, onSeal }) {
  if (!recovery?.text) return null;
  const actions = [];
  if (recovery.canCheck && onCheck) {
    actions.push(<Button key="check" color="inherit" size="small" disabled={Boolean(recovery.busy)} onClick={() => onCheck()}>{SETTING_REQUEST_CHECK_LABEL}</Button>);
  }
  if (recovery.canSeal && onSeal) {
    actions.push(<Button key="seal" color="inherit" size="small" disabled={Boolean(recovery.busy)} onClick={() => onSeal()}>{SETTING_REQUEST_SEAL_LABEL}</Button>);
  }
  return <Alert severity={recovery.severity || 'warning'} sx={{ mb: 1 }}
    action={actions.length ? <Stack direction="row" spacing={1}>{actions}</Stack> : null}>
    {recovery.text}
  </Alert>;
}
