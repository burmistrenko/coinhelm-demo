import { demoState } from '../../api/demoMode.js';

// The demo shows Grids as they were when its data was captured, so their running time stops there.
export function gridClockNow() {
  const capturedAt = Date.parse(demoState().snapshotAt || '');
  return demoState().enabled && Number.isFinite(capturedAt) ? capturedAt : Date.now();
}

export function gridWorkingDuration(startedAt, stoppedAt, now = gridClockNow()) {
  if (!startedAt) return '—';
  const start = Date.parse(startedAt);
  const end = stoppedAt ? Date.parse(stoppedAt) : now;
  if (!Number.isFinite(start) || !Number.isFinite(end)) return '—';
  const minutes = Math.floor(Math.max(0, end - start) / 60000);
  if (!minutes) return '< 1 min';
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const remainingMinutes = minutes % 60;
  return [days ? `${days} d` : '', hours ? `${hours} h` : '', `${remainingMinutes} min`].filter(Boolean).join(' ');
}
