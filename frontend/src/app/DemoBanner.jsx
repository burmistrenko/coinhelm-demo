import { Alert } from '@mui/material';
import { DEMO_READ_ONLY_MESSAGE, demoState } from '../api/demoMode';

// Shown on every page of the read-only demo instance.
export default function DemoBanner() {
  const demo = demoState();
  if (!demo.enabled) return null;
  return <Alert severity="info" variant="outlined" sx={{ borderRadius: 0, justifyContent: 'center', py: 0 }}>
    {demo.snapshot ? `Read-only demo · data snapshot of ${demo.snapshot}` : DEMO_READ_ONLY_MESSAGE}
  </Alert>;
}
