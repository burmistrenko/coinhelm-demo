import { normalizeGridAutomationDraft } from './gridAutomationAvailability.js';

// AUTO / MANUAL send the legacy geometry (cells count, optional full range); the explicit
// step + BUY + SELL triple must then be absent. Gradual build always needs the explicit form.
function legacyGeometry(config) {
  const { geometryMode, ...rest } = config;
  const pairs = (rest.symbols || []).some((row) => row?.enabled && row.sellStrategy === 'SOURCE_PAIRS_V1');
  if (!['AUTO', 'MANUAL'].includes(geometryMode) || rest.positionBuildMode === 'GRADUAL' || pairs) return rest;
  return {
    ...rest, stepPct: null, buyCells: null, sellCells: null, takeProfitPct: null,
    rangeMode: geometryMode, rangePct: geometryMode === 'MANUAL' ? String(rest.rangePct ?? '').trim().replace(',', '.') || null : null,
    takeProfitBufferPct: String(rest.takeProfitBufferPct ?? '').trim().replace(',', '.') || '0.10',
  };
}

export function gridRequestConfig(input) {
  if (!input || !Array.isArray(input.symbols)) return input;
  const config = legacyGeometry(input);
  const legacy = config !== input && config.stepPct === null && config.buyCells === null;
  return normalizeGridAutomationDraft({
    ...config,
    takeProfitPct: legacy ? null : String(config.takeProfitPct ?? "").trim().replace(",", ".") || null,
    symbols: config.symbols.filter((row) => row?.enabled).map((row) => ({ ...row, entryPrice: row.entryPrice === '' ? null : row.entryPrice ?? null, sellStrategy: row.sellStrategy === 'SOURCE_PAIRS_V1' ? row.sellStrategy : 'POSITION_AVERAGE' })),
  });
}
