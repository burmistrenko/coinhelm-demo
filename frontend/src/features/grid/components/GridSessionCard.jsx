import { useState } from 'react';
import { Alert, Box, Button, Card, CardContent, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Typography } from '@mui/material';
import AddOutlinedIcon from '@mui/icons-material/AddOutlined';
import PauseCircleOutlineOutlinedIcon from '@mui/icons-material/PauseCircleOutlineOutlined';
import PlayArrowOutlinedIcon from '@mui/icons-material/PlayArrowOutlined';
import StopOutlinedIcon from '@mui/icons-material/StopOutlined';

export default function GridSessionCard({ activeCount, scopeLabel, children, ...management }) {
  return <Card variant="outlined"><CardContent>
    <Stack direction="row" alignItems="center" spacing={1} useFlexGap flexWrap="wrap">
      <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap" useFlexGap sx={{ flexGrow: 1 }}>
        <Typography variant="h6" fontWeight={900}>Session in progress</Typography>
        {scopeLabel ? <Typography color="text.secondary">{scopeLabel}</Typography> : null}
        <Typography color="text.secondary">Active coins: {activeCount}</Typography>
      </Stack>
      <GridSessionManagement scopeLabel={scopeLabel} {...management} />
    </Stack>
    {children}
  </CardContent></Card>;
}

function GridSessionManagement({ disabled, liveBlocked, stopping, hasCycles, allStoppingAfterCycle, scopeLabel, onAdd, onCycle, onStop }) {
  const [open, setOpen] = useState(false);
  const choose = (action) => { setOpen(false); action(); };
  const actions = [
    { title: 'Add coins', text: 'Select and configure new coins for the current Grid session.', icon: AddOutlinedIcon, color: 'success', blocked: disabled || liveBlocked, action: onAdd },
    ...(hasCycles ? [{ title: allStoppingAfterCycle ? 'Continue cycles for all coins' : 'Stop all coins after the current cycle', text: allStoppingAfterCycle ? 'Allow further cycles within the specified limits.' : 'Let the current cycles finish; do not start subsequent cycles automatically.', icon: allStoppingAfterCycle ? PlayArrowOutlinedIcon : PauseCircleOutlineOutlinedIcon, color: allStoppingAfterCycle ? 'success' : 'warning', blocked: disabled, action: onCycle }] : []),
    { title: stopping ? 'Stopping…' : 'Stop everything', text: 'Cancel all Grid orders and close open positions after confirmation.', icon: StopOutlinedIcon, color: 'error', blocked: disabled, action: onStop },
  ];
  return <>
    <Button size="small" variant="outlined" onClick={() => setOpen(true)} sx={{ flexShrink: 0, gap: .5 }} aria-label={scopeLabel ? `Session management · ${scopeLabel}` : 'Session management'}>
      <StopOutlinedIcon color="error" fontSize="small" /><AddOutlinedIcon color="success" fontSize="small" />{hasCycles ? <PauseCircleOutlineOutlinedIcon color="warning" fontSize="small" /> : null}<Box component="span" sx={{ ml: .5 }}>Manage</Box>
    </Button>
    <Dialog open={open} onClose={() => setOpen(false)} fullWidth maxWidth="sm">
      <DialogTitle>Management · Session{scopeLabel ? ` · ${scopeLabel}` : ''}</DialogTitle>
      <DialogContent dividers>
        {disabled ? <Alert severity="info" sx={{ mb: 1 }}>Management is temporarily unavailable: wait for the current grid operation to complete.</Alert> : null}
        <Stack spacing={1}>
          {actions.map(({ title, text, icon: Icon, color, blocked, action }) => <Button key={title} variant="outlined" color={color} disabled={blocked} onClick={() => choose(action)} sx={{ justifyContent: 'flex-start', textAlign: 'left', gap: 1.5, px: 1.5, py: 1.25, textTransform: 'none' }}>
            <Icon sx={{ flexShrink: 0 }} /><Box><Typography component="span" display="block" fontWeight={800}>{title}</Typography><Typography component="span" display="block" variant="body2" color="text.secondary">{text}</Typography></Box>
          </Button>)}
        </Stack>
      </DialogContent>
      <DialogActions><Button onClick={() => setOpen(false)}>Close</Button></DialogActions>
    </Dialog>
  </>;
}
