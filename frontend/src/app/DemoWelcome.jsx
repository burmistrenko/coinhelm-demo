import { useEffect, useState } from 'react';
import {
  Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent, Grid, IconButton, Paper, Slide, Stack, Typography,
} from '@mui/material';
import { alpha } from '@mui/material/styles';
import CloseOutlinedIcon from '@mui/icons-material/CloseOutlined';
import CookieOutlinedIcon from '@mui/icons-material/CookieOutlined';
import GitHubIcon from '@mui/icons-material/GitHub';
import HistoryOutlinedIcon from '@mui/icons-material/HistoryOutlined';
import LockOutlinedIcon from '@mui/icons-material/LockOutlined';
import PhotoCameraOutlinedIcon from '@mui/icons-material/PhotoCameraOutlined';
import SailingOutlinedIcon from '@mui/icons-material/SailingOutlined';
import SensorsOutlinedIcon from '@mui/icons-material/SensorsOutlined';
import { demoState } from '../api/demoMode';
import {
  COOKIE_NOTICE_KEY, DEMO_INTRO_EVENT, DEMO_INTRO_KEY, SOURCE_CODE_URL, markNoticeSeen, noticeSeen, snapshotDay,
} from './demoIntro';

function SourceCard({ icon, tag, color, title, children }) {
  return <Card variant="outlined" sx={{ height: '100%', bgcolor: (theme) => alpha(theme.palette[color].main, 0.06), borderColor: (theme) => alpha(theme.palette[color].main, 0.35) }}>
    <CardContent>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1.5 }}>
        <Box sx={{ display: 'grid', placeItems: 'center', width: 36, height: 36, flexShrink: 0, borderRadius: '50%', color: `${color}.main`, bgcolor: (theme) => alpha(theme.palette[color].main, 0.14) }}>{icon}</Box>
        <Chip size="small" color={color} variant="outlined" label={tag} sx={{ minWidth: 0 }} />
      </Stack>
      <Typography fontWeight={800} sx={{ mb: 0.75 }}>{title}</Typography>
      <Typography variant="body2" color="text.secondary">{children}</Typography>
    </CardContent>
  </Card>;
}

// Shown once per browser on the read-only demo: what is live, what is a snapshot, what is history.
export function DemoWelcome({ onClosed }) {
  const demo = demoState();
  const [open, setOpen] = useState(() => demo.enabled && !noticeSeen(DEMO_INTRO_KEY));
  useEffect(() => {
    if (!demo.enabled) return undefined;
    if (!open) onClosed?.();
    const reopen = () => setOpen(true);
    window.addEventListener(DEMO_INTRO_EVENT, reopen);
    return () => window.removeEventListener(DEMO_INTRO_EVENT, reopen);
  }, [demo.enabled, open, onClosed]);
  if (!demo.enabled) return null;
  const close = () => { markNoticeSeen(DEMO_INTRO_KEY); setOpen(false); };
  const captured = snapshotDay(demo.snapshotAt, demo.snapshot);
  return <Dialog open={open} onClose={close} maxWidth="md" fullWidth aria-labelledby="demo-welcome-title">
    <IconButton aria-label="Close" onClick={close} sx={{ position: 'absolute', top: 8, right: 8, color: 'text.secondary' }}>
      <CloseOutlinedIcon />
    </IconButton>
    <DialogContent sx={{ p: { xs: 2.5, sm: 4 }, pt: { xs: 5, sm: 4 } }}>
      <Stack spacing={3}>
        <Stack direction="row" spacing={2} alignItems="center" sx={{ pr: { sm: 4 } }}>
          <Box sx={{ display: 'grid', placeItems: 'center', width: 56, height: 56, flexShrink: 0, borderRadius: 3, color: 'primary.main', border: '1px solid', borderColor: (theme) => alpha(theme.palette.primary.main, 0.4), bgcolor: (theme) => alpha(theme.palette.primary.main, 0.1) }}>
            <SailingOutlinedIcon sx={{ fontSize: 32 }} />
          </Box>
          <Box>
            <Typography id="demo-welcome-title" variant="h5" fontWeight={900}>Welcome to CoinHelm</Typography>
            <Typography color="text.secondary">A read-only demo of a self-hosted workspace for grid trading on Binance and Bybit futures. The project is in active development.</Typography>
          </Box>
        </Stack>
        <Grid container spacing={2}>
          <Grid size={{ xs: 12, md: 4 }}>
            <SourceCard icon={<SensorsOutlinedIcon fontSize="small" />} tag="Live data" color="success" title="Market data">
              Market prices, charts and volatility come straight from the public exchange APIs.
            </SourceCard>
          </Grid>
          <Grid size={{ xs: 12, md: 4 }}>
            <SourceCard icon={<PhotoCameraOutlinedIcon fontSize="small" />} tag={captured ? `Snapshot · ${captured}` : 'Snapshot'} color="info" title="Accounts and running Grids">
              Balances, positions, open orders and the running Grids were captured from the demo accounts at that moment.
            </SourceCard>
          </Grid>
          <Grid size={{ xs: 12, md: 4 }}>
            <SourceCard icon={<HistoryOutlinedIcon fontSize="small" />} tag="Real history" color="primary" title="Completed Grids">
              Completed Grids and their results come from trading on exchange demo accounts and are verified against exchange records. Order IDs and account names are replaced.
            </SourceCard>
          </Grid>
        </Grid>
        <Stack direction="row" spacing={1.5} alignItems="center" sx={{ p: 2, borderRadius: 2, bgcolor: 'action.hover' }}>
          <LockOutlinedIcon fontSize="small" sx={{ flexShrink: 0, color: 'text.secondary' }} />
          <Typography variant="body2" color="text.secondary">Read-only: nothing here places orders or changes settings. The server holds no exchange keys, and the demo accounts use exchange test funds, not real money.</Typography>
        </Stack>
      </Stack>
    </DialogContent>
    <DialogActions sx={{ px: { xs: 2.5, sm: 4 }, pb: { xs: 2.5, sm: 3 }, gap: 1, flexWrap: 'wrap' }}>
      <Button variant="outlined" startIcon={<GitHubIcon />} href={SOURCE_CODE_URL} target="_blank" rel="noopener noreferrer">Source code</Button>
      <Button variant="contained" onClick={close} autoFocus>Explore the demo</Button>
    </DialogActions>
  </Dialog>;
}

// The demo sets one essential cookie (the sign-in refresh token) and nothing for analytics,
// so there is nothing to consent to: the notice informs once and is dismissed.
export function CookieNotice({ ready }) {
  const [open, setOpen] = useState(() => demoState().enabled && !noticeSeen(COOKIE_NOTICE_KEY));
  if (!demoState().enabled) return null;
  const close = () => { markNoticeSeen(COOKIE_NOTICE_KEY); setOpen(false); };
  return <Slide direction="up" in={open && ready} mountOnEnter unmountOnExit>
    <Paper elevation={8} role="region" aria-label="Cookies" sx={{ position: 'fixed', zIndex: 1400, left: { xs: 12, sm: 24 }, right: { xs: 12, sm: 'auto' }, bottom: { xs: 12, sm: 24 }, maxWidth: 420, p: 2.5, borderRadius: 3, border: '1px solid', borderColor: 'divider' }}>
      <Stack spacing={1.5}>
        <Stack direction="row" spacing={1} alignItems="center">
          <CookieOutlinedIcon color="primary" fontSize="small" />
          <Typography fontWeight={800}>Cookies</Typography>
        </Stack>
        <Typography variant="body2" color="text.secondary">This site uses one essential cookie to keep you signed in. No analytics, advertising or tracking cookies.</Typography>
        <Typography variant="body2" color="text.secondary">Interface preferences such as language are stored in your browser.</Typography>
        <Box sx={{ display: 'flex', justifyContent: 'flex-end' }}><Button variant="contained" size="small" onClick={close}>Got it</Button></Box>
      </Stack>
    </Paper>
  </Slide>;
}

// Welcome first, then the cookie notice, so the two never cover each other.
export default function DemoNotices() {
  const [welcomeClosed, setWelcomeClosed] = useState(false);
  return <><DemoWelcome onClosed={() => setWelcomeClosed(true)} /><CookieNotice ready={welcomeClosed} /></>;
}
