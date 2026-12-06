import { normalizeGridAutomationDraft } from './gridAutomationAvailability.js';

export function applyMarketStudyToDraft(draft, study) {
  if (!study?.normal || !study.plan || !study.inputs) throw new Error('The calculation does not contain a valid grid.');
  const symbol = study.symbol;
  const rows = [...draft.symbols];
  if (!rows.some(row => row.symbol === symbol)) rows.push({ symbol, stopLossPct: null });
  return normalizeGridAutomationDraft({
    ...draft,
    investmentMode: 'PER_SYMBOL',
    leverage: study.inputs.leverage,
    minNetProfitUsdt: study.inputs.minimumNetUsdt,
    geometryMode: 'EXPLICIT',
    rangeMode: 'MANUAL',
    rangePct: study.plan.requestedRangePct,
    gridCount: study.plan.gridCount,
    buyCells: study.plan.gridCount / 2,
    sellCells: (study.plan.initialSellCells ?? 1) + 1,
    stepPct: study.plan.stepPct,
    takeProfitPct: '', // New setup uses the shared 0.5% distance from its full closing ladder.
    symbols: rows.map(row => ({ ...row, enabled: row.symbol === symbol,
      ...(row.symbol === symbol ? { investmentUsdt: study.inputs.marginUsdt } : {}) })),
  });
}
