import { normalizeGridAutomationDraft } from './gridAutomationAvailability.js';

// Old drafts remain untouched on the server until the user saves this form.
export function explicitGridDraft(config, keepMode) {
  if (!config) return config;
  // geometryMode is a UI-only choice (EXPLICIT / AUTO / MANUAL); the server does not store it.
  const geometryMode = keepMode ?? config.geometryMode;
  const half = Math.floor(Number(config.gridCount || 8) / 2);
  return normalizeGridAutomationDraft({
    ...config,
    buyCells: config.buyCells ?? half,
    sellCells: config.sellCells ?? 1,
    stepPct: config.stepPct ?? (config.rangeMode === 'MANUAL' && Number(config.rangePct) > 0
      ? String(Number(config.rangePct) / Number(config.gridCount)) : ''),
    takeProfitPct: config.takeProfitPct ?? '',
    ...(geometryMode ? { geometryMode } : {}),
  });
}

export function initialGridLots(draft) {
  const sells = Number(draft?.sellCells);
  return Number.isInteger(sells) && sells > 0 ? sells : null;
}
