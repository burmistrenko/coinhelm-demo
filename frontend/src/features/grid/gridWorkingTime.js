export function gridWorkingDuration(startedAt, stoppedAt, now = Date.now()) {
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
