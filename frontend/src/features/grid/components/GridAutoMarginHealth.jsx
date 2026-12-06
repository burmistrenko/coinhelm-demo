import { useEffect, useState } from 'react';
import { Alert, Typography } from '@mui/material';
import { autoMarginObservationDetails, autoMarginStatus } from '../gridAutoMarginStatus.js';

export default function GridAutoMarginHealth({ row }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 5000); return () => clearInterval(timer); }, []);
  if (!row.auto_margin_enabled || !['RUNNING', 'POSITION_ONLY', 'RESTARTING'].includes(row.status)) return null;
  const view = autoMarginStatus(row, now);
  // last-known reason (stale only) and factual check time/age; display only, no protection claim.
  const details = autoMarginObservationDetails(view.observation);
  return <Alert severity={view.severity}>
    {view.message}
    {details.map(line => <Typography key={line} variant="caption" display="block">{line}</Typography>)}
  </Alert>;
}
