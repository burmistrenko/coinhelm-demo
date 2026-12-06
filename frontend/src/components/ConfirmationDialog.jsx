import { useId } from 'react';
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Typography,
} from '@mui/material';

export default function ConfirmationDialog({
  open,
  title,
  description,
  details = [],
  severity = 'warning',
  confirmLabel = 'Confirm',
  confirmColor = 'primary',
  busy = false,
  confirmDisabled = false,
  actionError,
  onRefresh,
  refreshing = false,
  onCancel,
  onConfirm,
}) {
  const titleId = useId();
  return <Dialog
    open={Boolean(open)}
    onClose={() => { if (!busy) onCancel(); }}
    fullWidth
    maxWidth="sm"
    aria-labelledby={titleId}
  >
    <DialogTitle id={titleId}>{title}</DialogTitle>
    <DialogContent dividers>
      <Alert severity={severity} sx={{ mb: details.length ? 2 : 0 }}>{description}</Alert>
      {details.length ? <Stack spacing={1}>
        {details.map((detail) => <Typography variant="body2" key={detail}>• {detail}</Typography>)}
      </Stack> : null}
      {actionError ? <Alert severity="error" sx={{ mt: 2 }}>{actionError}</Alert> : null}
    </DialogContent>
    <DialogActions sx={{ px: 3, py: 2 }}>
      {onRefresh ? <Button onClick={onRefresh} disabled={busy || refreshing} sx={{ mr: 'auto' }}>
        {refreshing ? 'Refreshing…' : 'Refresh data'}
      </Button> : null}
      <Button onClick={onCancel} disabled={busy}>Cancel</Button>
      <Button variant="contained" color={confirmColor} onClick={onConfirm} disabled={busy || refreshing || confirmDisabled} autoFocus>
        {busy ? 'Processing…' : confirmLabel}
      </Button>
    </DialogActions>
  </Dialog>;
}
