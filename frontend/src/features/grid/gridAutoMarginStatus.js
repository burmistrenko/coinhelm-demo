// Freshness is a display warning, never a trading or funding threshold.
export const AUTO_MARGIN_FRESH_MS = 60_000;

// display only: factual time of a matching worker observation. The age is derived only from a
// parseable checkedAt that is not later than the device clock; otherwise the time is explicitly unconfirmed.
function observationTime(checkedAt, now) {
  if (checkedAt == null || checkedAt === '') return { checkedAtMs: null, ageMs: null, timeConfirmed: false, timeIssue: 'MISSING' };
  const checkedAtMs = Date.parse(checkedAt);
  if (!Number.isFinite(checkedAtMs) || !Number.isFinite(now)) return { checkedAtMs: null, ageMs: null, timeConfirmed: false, timeIssue: 'INVALID' };
  if (checkedAtMs > now) return { checkedAtMs: null, ageMs: null, timeConfirmed: false, timeIssue: 'FUTURE' };
  return { checkedAtMs, ageMs: now - checkedAtMs, timeConfirmed: true, timeIssue: null };
}

// Additive presentation metadata; never changes enabled/label/severity/message of the classification.
function observationMeta(health, now, current) {
  const lastKnownMessage = typeof health.message === 'string' && health.message.trim() ? health.message : null;
  return { current, status: health.status ?? null, lastKnownMessage, ...observationTime(health.checkedAt, now) };
}

export function formatAutoMarginAge(ageMs) {
  if (!Number.isFinite(ageMs) || ageMs < 0) return null;
  if (ageMs < 1000) return 'less than 1 s';
  const totalSeconds = Math.floor(ageMs / 1000);
  const seconds = totalSeconds % 60;
  const totalMinutes = Math.floor(totalSeconds / 60);
  const minutes = totalMinutes % 60;
  const totalHours = Math.floor(totalMinutes / 60);
  const hours = totalHours % 24;
  const days = Math.floor(totalHours / 24);
  if (totalMinutes < 1) return `${seconds} s`;
  if (totalHours < 1) return `${minutes} min ${seconds} s`;
  if (days < 1) return `${hours} h ${minutes} min`;
  return `${days} d ${hours} h`;
}

// Text lines shown under the status message. Stale: the last known reason, explicitly not current protection.
export function autoMarginObservationDetails(observation) {
  if (!observation) return [];
  const lines = [];
  if (!observation.current && observation.lastKnownMessage) lines.push(`Last known reason, does not confirm current protection: ${observation.lastKnownMessage}`);
  const age = observation.timeConfirmed ? formatAutoMarginAge(observation.ageMs) : null;
  if (observation.timeConfirmed && age) lines.push(`Checked: ${new Date(observation.checkedAtMs).toLocaleString('en-US')} · ${age} ago`);
  else if (observation.timeIssue === 'FUTURE') lines.push('Check time not confirmed: the timestamp is later than the current device time.');
  else lines.push('Check time not confirmed: the timestamp is missing or invalid.');
  return lines;
}

export function autoMarginStatus(row, now = Date.now()) {
  const retained = row.status === 'POSITION_ONLY';
  const authorized = !retained || (row.auto_margin_retained_generation != null && String(row.auto_margin_retained_generation) === String(row.cycle_generation));
  const enabled = Boolean(row.auto_margin_enabled && ['RUNNING', 'POSITION_ONLY', 'RESTARTING'].includes(row.status) && authorized);
  if (!row.auto_margin_enabled || !['RUNNING', 'POSITION_ONLY', 'RESTARTING'].includes(row.status)) return { enabled: false, label: 'Off', severity: 'info', message: 'Auto-top-up is disabled for this position.', observation: null };
  if (!authorized) return { enabled: false, label: "Doesn't work", severity: 'error', message: 'Auto margin is not working: its authorization does not match the current position cycle.', observation: null };
  const health = row.auto_margin_observation;
  // Mismatched cycle/revision: the old reason is never exposed (not even as history).
  if (!health || String(health.cycleGeneration) !== String(row.cycle_generation) || Number(health.policyRevision) !== Number(row.auto_margin_revision)) return { enabled, label: 'Awaiting review', severity: 'warning', message: 'Automargin is enabled, but the bot has not yet verified this setting.', observation: null };
  const age = now - Date.parse(health.checkedAt);
  if (!Number.isFinite(age) || age < -AUTO_MARGIN_FRESH_MS || age > AUTO_MARGIN_FRESH_MS) return { enabled, label: 'No recent check', severity: 'error', message: 'There has been no recent confirmation of the automargin check for more than a minute. Protection requires attention.', observation: observationMeta(health, now, false) };
  const observation = observationMeta(health, now, true);
  if (health.status === 'ACTIVE') return { enabled, label: '<3% → double the buffer', severity: 'success', message: health.message, observation };
  if (health.status === 'CHECKING') return { enabled, label: 'Checking', severity: 'info', message: health.message, observation };
  return { enabled, label: health.status === 'VERIFYING' || health.status === 'CONFIRMED' ? 'Confirming the margin top-up' : 'Needs attention', severity: health.status === 'NO_FUNDS' || health.status === 'BLOCKED' || health.status === 'UNCERTAIN' ? 'error' : 'warning', message: health.message, observation };
}
