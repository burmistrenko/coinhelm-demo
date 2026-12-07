import { Alert, Button } from '@mui/material';
import { DEMO_READ_ONLY_MESSAGE, demoState } from '../api/demoMode';
import { DEMO_INTRO_EVENT } from './demoIntro';

// Shown on every page of the read-only demo instance; reopens the welcome dialog.
export default function DemoBanner() {
  const demo = demoState();
  if (!demo.enabled) return null;
  return <Alert severity="info" variant="outlined" sx={{ borderRadius: 0, justifyContent: 'center', alignItems: 'center', py: 0 }}
    action={<Button color="inherit" size="small" onClick={() => window.dispatchEvent(new Event(DEMO_INTRO_EVENT))}>About this demo</Button>}>
    {demo.snapshot ? `Read-only demo · data snapshot of ${demo.snapshot}` : DEMO_READ_ONLY_MESSAGE}
  </Alert>;
}
