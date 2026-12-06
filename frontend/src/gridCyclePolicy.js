const CYCLING_STATUSES = new Set(['STARTING', 'ENTERING', 'RUNNING', 'RESTARTING']);

// Internal cycle_number remains the durable journal identity. A manual relaunch
// resets cycle_start_number; only automatic continuation advances the display.
export function cycleNumberWithinLaunch(row = {}, plan = {}) {
  const raw = row.cycle_number;
  const start = row.cycle_start_number ?? plan.cycle_start_number
    ?? (['SHORT', 'NEUTRAL'].includes(row.grid_type) || Number(raw) === 0 ? 0 : null);
  if (raw == null || raw === '' || start == null || start === '') return null;
  const cycle = Number(raw), origin = Number(start);
  return Number.isSafeInteger(cycle) && Number.isSafeInteger(origin) && origin >= 0 && cycle >= origin
    ? cycle - origin + 1 : null;
}

export function configuredCycleProgress(row = {}) {
  const cycle = cycleNumberWithinLaunch(row);
  return cycle == null ? '—' : `${cycle} / ${row.cycle_limit ?? '∞'}`;
}

export function workingCycleProgress(row = {}) {
  if (row.status !== 'POSITION_ONLY') return configuredCycleProgress(row);
  const cycle = cycleNumberWithinLaunch(row) ?? '—';
  return `Cycle ${cycle} · cycles stopped`;
}

export function canChangeCyclePolicy(row) {
  return Boolean(row && CYCLING_STATUSES.has(row.status));
}

export function cyclePolicyRows(rows = []) {
  return rows.filter(canChangeCyclePolicy);
}

export function allCyclesMarkedToStop(rows = []) {
  const eligible = cyclePolicyRows(rows);
  return eligible.length > 0 && eligible.every((row) => row.stop_after_cycle === true);
}
