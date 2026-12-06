// Demo only: immediate propagation of an EXACT server-confirmed Grid automation setting
// (PUT automation controls answered with { automation_controls, automation_revision }) into the
// authoritative GridWorkspace state row, so dependent UI (ordinary BUY/SELL price pencils) follows the
// accepted policy at once instead of after the next periodic state read.
//
// Scope: UI state propagation only. The server already enforces the policy; nothing here sends a request,
// changes a setting body, a numeric value, a worker/native status or the save retry contract.
// - Only the accepted SETTING is applied (controls + revision). No native/shift status is fabricated:
//   a confirmed shift change clears the old `grid_shift_state` exactly like the server does on that write,
//   so no stale READY/MOVING/VERIFYING/WAITING/ALIGNED is shown for the new revision.
// - Exact context: same account, run, coin, RUNNING status, cycle generation; the row must still be at the
//   operation's base revision and the result must be base + 1 with strictly boolean controls containing the
//   requested control/value. Anything else (missing/malformed result, foreign context, newer or older row)
//   is refused and the regular state read stays authoritative. A row already showing the same result is
//   reported as CURRENT and left untouched (idempotent).
// - Immutable: only the matching row object is replaced; every other field, row and coin is retained.

export const GRID_AUTOMATION_CONTROL_KEYS = Object.freeze(['shift', 'extra_sell']);

const identity = (value) => (typeof value === 'string' ? value
  : typeof value === 'number' && Number.isFinite(value) ? String(value) : '');

// Non-negative safe integer; a canonical decimal string is accepted for a SQL-serialised value.
const revisionOf = (value) => {
  const number = typeof value === 'string' && /^(0|[1-9]\d*)$/.test(value) ? Number(value) : value;
  return Number.isSafeInteger(number) && number >= 0 ? number : null;
};

const plainObject = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);

function strictControls(controls) {
  if (!plainObject(controls)) return null;
  const keys = Object.keys(controls);
  if (!GRID_AUTOMATION_CONTROL_KEYS.every((key) => keys.includes(key))) return null;
  if (keys.some((key) => typeof controls[key] !== 'boolean')) return null;
  return Object.freeze({ ...controls });
}

function sameControls(current, expected) {
  if (!plainObject(current)) return false;
  const keys = Object.keys(expected);
  return Object.keys(current).length === keys.length && keys.every((key) => current[key] === expected[key]);
}

// Validates a captured operation + its exact server result. Returns a frozen normalised setting or null.
export function confirmedGridAutomationSetting(operation) {
  if (!plainObject(operation)) return null;
  const { accountId, runId, symbol, cycleGeneration, baseRevision, control, enabled, result } = operation;
  if (!identity(accountId) || !identity(runId) || !identity(symbol) || !identity(cycleGeneration)) return null;
  if (!GRID_AUTOMATION_CONTROL_KEYS.includes(control) || typeof enabled !== 'boolean') return null;
  const base = revisionOf(baseRevision);
  if (base === null || !plainObject(result)) return null;
  const revision = revisionOf(result.automation_revision);
  if (revision === null || revision !== base + 1) return null;
  const controls = strictControls(result.automation_controls);
  if (!controls || controls[control] !== enabled) return null;
  return Object.freeze({
    accountId: identity(accountId), runId: identity(runId), symbol: identity(symbol), cycleGeneration: identity(cycleGeneration),
    control, enabled, baseRevision: base, revision, controls,
  });
}

// Pure: returns { status: 'APPLIED' | 'CURRENT' | 'REJECTED', reason?, data }. `data` is the SAME reference
// unless status is APPLIED.
export function applyConfirmedGridAutomation(data, operation, accountId) {
  const reject = (reason) => ({ status: 'REJECTED', reason, data });
  const setting = confirmedGridAutomationSetting(operation);
  if (!setting) return reject('MALFORMED');
  if (!identity(accountId) || setting.accountId !== identity(accountId)) return reject('ACCOUNT');
  const symbols = data?.state?.symbols;
  if (!Array.isArray(symbols)) return reject('NO_STATE');
  const matches = symbols.filter((row) => plainObject(row)
    && identity(row.run_id) === setting.runId && identity(row.symbol) === setting.symbol);
  if (matches.length !== 1) return reject('ROW');
  const [row] = matches;
  if (row.status !== 'RUNNING') return reject('STATUS');
  if (identity(row.cycle_generation) !== setting.cycleGeneration) return reject('GENERATION');
  const current = revisionOf(row.automation_revision);
  if (current !== null && current === setting.revision) {
    return sameControls(row.automation_controls, setting.controls) ? { status: 'CURRENT', data } : reject('CONFLICT');
  }
  if (current === null || current !== setting.baseRevision) return reject('REVISION');
  const patched = {
    ...row,
    automation_controls: { ...setting.controls },
    automation_revision: setting.revision,
    ...(setting.control === 'shift' ? { grid_shift_state: null } : {}),
  };
  return {
    status: 'APPLIED',
    data: { ...data, state: { ...data.state, symbols: symbols.map((item) => (item === row ? patched : item)) } },
  };
}

// GridWorkspace integration (Demo only). Re-checks THIS workspace instance and the LATEST confirmed state
// row (dataRef). On APPLIED: (1) advances only the grid read epoch so an OLDER in-flight state read (possibly
// started before the write committed) can no longer overwrite the accepted policy (in-flight counters are not
// touched; a read started afterwards is accepted normally); (2) updates dataRef synchronously so callback-time
// re-checks see the accepted policy; (3) queues the same pure patch on React state (re-validated against the
// actual previous state, so a newer queued state is never overwritten). Returns the status string.
export function confirmGridAutomationForWorkspace({ tradingMode, accountId, mountedRef, dataRef, requestIdRef, setData }, operation) {
  if (tradingMode !== 'DEMO' || !mountedRef?.current || !dataRef || !requestIdRef?.current || typeof setData !== 'function') return 'REJECTED';
  const outcome = applyConfirmedGridAutomation(dataRef.current, operation, accountId);
  if (outcome.status !== 'APPLIED') return outcome.status;
  requestIdRef.current.grid += 1;
  dataRef.current = outcome.data;
  setData((previous) => applyConfirmedGridAutomation(previous, operation, accountId).data);
  return 'APPLIED';
}
