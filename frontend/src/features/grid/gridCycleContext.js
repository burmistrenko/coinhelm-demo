import { cyclePolicyRows } from './gridCyclePolicy.js';

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function captureGridContext(data, rows) {
  const runId = data?.state?.run?.id;
  if (!uuid.test(runId) || !rows.length || rows.some(row => !uuid.test(row.cycle_generation)
    || !Number.isSafeInteger(row.cycle_policy_revision) || row.cycle_policy_revision < 0)) {
    throw new Error('The generation and cycle policy are unconfirmed. Refresh the data before confirming.');
  }
  return { runId, targets: rows.map(row => ({ symbol: row.symbol,
    cycleGeneration: row.cycle_generation, policyRevision: row.cycle_policy_revision,
  })).sort((a,b) => a.symbol.localeCompare(b.symbol)) };
}

export function captureCycleContext(data, symbol = null) {
  return captureGridContext(data, cyclePolicyRows(data?.state?.symbols || []).filter(row => !symbol || row.symbol === symbol));
}
