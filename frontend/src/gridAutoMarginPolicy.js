// Binance Demo / Bybit Demo only: read-only availability of an explicit auto-margin ON/OFF save.
//
// The Grid state response carries, for Demo runs only, a server-computed fact on every symbol row:
//   auto_margin_save_available: boolean, auto_margin_save_reason: string | null
// computed with the same predicates as the authoritative backend admission (run status / stop flag /
// target status / PENDING or PROCESSING command for this coin or a STOP_ALL of the run). It is advisory
// only: the read can race, so the backend admission in the save transaction stays authoritative.
// Live / non-Demo: always '' (legacy behaviour; the fields are not consulted).
// No amount, threshold or reserve is computed here.
//
// Demo only: the same server read also carries
//   downside_save_available: boolean, downside_save_reason: string | null
// for the existing downside-protection ON/OFF/profit-buffer save (same run/pending predicates; target coin
// must be RUNNING). Same reader, same safe-block rule; its missing-fact text is the existing downside text.
//
// Demo only: the same server read also carries
//   buy_streak_save_available: boolean, buy_streak_save_reason: string | null
// for the existing BUY-streak limit save (same run/pending predicates; target coin must be RUNNING). Same
// reader, same safe-block rule; its missing-fact text is the existing BUY-streak refusal text.
//
// Demo only: the same server read also carries
//   automation_save_available: boolean, automation_save_reason: string | null
// for the existing automation-controls save (shift / extra_sell; same run/pending predicates; target coin must
// be RUNNING). Same reader, same safe-block rule; its missing-fact text is the existing automation stale text.
// `gridAutomationBlockedReason` additionally requires loaded strict-boolean controls (missing/malformed values are
// never an implicit OFF opt-in) and, per control, keeps the existing shift-only SOURCE_PAIRS refusal (extra_sell
// stays available). Live / non-Demo: always ''.

// Existing translated wording (same text as the backend STALE refusal); used when a Demo row carries no
// availability fact, so a missing fact is an explicit safe block, never an implicit "available".
export const GRID_AUTO_MARGIN_FACT_MISSING = 'The cycle or auto margin setting changed. Refresh the card.';
// existing wording of the downside save refusal (backend DOWNSIDE_STALE_TEXT, unchanged).
export const GRID_DOWNSIDE_FACT_MISSING = 'The cycle has changed or protective closure has already begun. Update your card.';
// existing wording of the BUY-streak save refusal (backend BUY_STREAK_STALE_TEXT, unchanged).
export const GRID_BUY_STREAK_FACT_MISSING = 'The BUY protection cycle or setting has changed. Update your card.';
// existing wording of the automation save refusal (backend AUTOMATION_STALE_TEXT, unchanged).
export const GRID_AUTOMATION_FACT_MISSING = 'The cycle or settings have changed. Update your card.';
// existing GridAutomationControls text for controls that are not loaded (unchanged wording).
export const GRID_AUTOMATION_VALUES_MISSING = 'Automation settings have not loaded yet. Wait for the data to refresh.';
// existing backend refusal of shift ON in SOURCE_PAIRS mode (unchanged wording; shift only).
export const GRID_AUTOMATION_SOURCE_PAIRS = 'Automation based on the average entry price is unavailable in Source pairs mode.';

const SETTING_FACTS = {
  autoMargin: { available: 'auto_margin_save_available', reason: 'auto_margin_save_reason', missing: GRID_AUTO_MARGIN_FACT_MISSING },
  downside: { available: 'downside_save_available', reason: 'downside_save_reason', missing: GRID_DOWNSIDE_FACT_MISSING },
  buyStreak: { available: 'buy_streak_save_available', reason: 'buy_streak_save_reason', missing: GRID_BUY_STREAK_FACT_MISSING },
  automation: { available: 'automation_save_available', reason: 'automation_save_reason', missing: GRID_AUTOMATION_FACT_MISSING },
};

// Shared reader of a Demo per-coin setting availability fact. '' = available (or non-Demo legacy).
export function gridSettingBlockedReason(tradingMode, row, setting) {
  if (tradingMode !== 'DEMO') return '';
  const facts = SETTING_FACTS[setting];
  if (!facts) throw new Error(`unknown Grid setting ${setting}`);
  if (!row) return facts.missing;
  if (row[facts.available] === true) return '';
  if (row[facts.available] === false) {
    const reason = typeof row[facts.reason] === 'string' ? row[facts.reason].trim() : '';
    return reason || facts.missing;
  }
  return facts.missing;
}

export function gridAutoMarginBlockedReason(tradingMode, row) {
  return gridSettingBlockedReason(tradingMode, row, 'autoMargin');
}

// BUY-streak limit save availability (Demo only; Live/non-Demo always '').
export function gridBuyStreakBlockedReason(tradingMode, row) {
  return gridSettingBlockedReason(tradingMode, row, 'buyStreak');
}

// downside save availability. With `reviewed` (the row the user acted on), the LATEST row must
// also still be the same RUNNING cycle with the same downside revision; otherwise the existing downside
// stale text is returned (a save from a stale view is never sent; the server CAS would refuse it anyway).
export function gridDownsideBlockedReason(tradingMode, row, reviewed = null) {
  const reason = gridSettingBlockedReason(tradingMode, row, 'downside');
  if (reason || tradingMode !== 'DEMO' || !reviewed) return reason;
  if (row.status !== 'RUNNING'
    || String(row.cycle_generation ?? '') !== String(reviewed.cycle_generation ?? '')
    || String(row.downside_protection_revision ?? '') !== String(reviewed.downside_protection_revision ?? '')) {
    return GRID_DOWNSIDE_FACT_MISSING;
  }
  return '';
}

// both automation controls present as strict booleans (never an implicit OFF for missing/null/{}).
export function gridAutomationControlsLoaded(controls) {
  return Boolean(controls) && typeof controls === 'object' && !Array.isArray(controls)
    && typeof controls.shift === 'boolean' && typeof controls.extra_sell === 'boolean';
}

// automation-controls save availability (Demo only; Live/non-Demo always '').
// Order: server fact (pending command / STOP_ALL / stop flag / run or coin status, missing fact) -> RUNNING ->
// loaded strict-boolean controls -> (control 'shift' only) SOURCE_PAIRS -> (with `reviewed`, the row the user
// acted on) same cycle generation and automation revision. '' = available.
export function gridAutomationBlockedReason(tradingMode, row, { reviewed = null, control = null } = {}) {
  const reason = gridSettingBlockedReason(tradingMode, row, 'automation');
  if (reason || tradingMode !== 'DEMO') return reason;
  if (row.status !== 'RUNNING') return GRID_AUTOMATION_FACT_MISSING;
  if (!gridAutomationControlsLoaded(row.automation_controls)) return GRID_AUTOMATION_VALUES_MISSING;
  if (control === 'shift' && row.sell_strategy === 'SOURCE_PAIRS_V1') return GRID_AUTOMATION_SOURCE_PAIRS;
  if (reviewed && (String(row.run_id ?? '') !== String(reviewed.run_id ?? '')
    || String(row.symbol ?? '') !== String(reviewed.symbol ?? '')
    || String(row.cycle_generation ?? '') !== String(reviewed.cycle_generation ?? '')
    || String(row.automation_revision ?? '') !== String(reviewed.automation_revision ?? ''))) {
    return GRID_AUTOMATION_FACT_MISSING;
  }
  return '';
}

// The latest confirmed state row for the same run and coin (null when the run/coin is no longer shown).
export function latestGridSymbolRow(data, row) {
  if (!row) return null;
  const symbols = data?.state?.symbols;
  if (!Array.isArray(symbols)) return null;
  return symbols.find((item) => item?.symbol === row.symbol && String(item?.run_id ?? '') === String(row.run_id ?? '')) || null;
}
