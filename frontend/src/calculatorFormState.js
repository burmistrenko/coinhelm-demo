export const DEFAULT_CALCULATOR_FORM = Object.freeze({
  symbol: '',
  direction: 'LONG',
  orderKind: 'LIMIT',
  entryPrice: '',
  takeProfitPct: '',
  stopLossPct: '',
  marginUsdt: '',
  leverage: '1',
  fundingHours: '8',
  demoMakerFeePct: '',
  demoTakerFeePct: '',
});

const STORAGE_PREFIX = 'coinhelm.calculator.form';
const TEXT_FIELDS = [
  'entryPrice', 'takeProfitPct', 'stopLossPct', 'marginUsdt', 'leverage',
  'fundingHours', 'demoMakerFeePct', 'demoTakerFeePct',
];

export function calculatorFormStorageKey(accountId) {
  return `${STORAGE_PREFIX}.${String(accountId || 'default')}`;
}

export function readCalculatorForm(storage, accountId, allowedSymbols = []) {
  try {
    const stored = JSON.parse(storage?.getItem(calculatorFormStorageKey(accountId)) || 'null');
    if (!stored || typeof stored !== 'object' || Array.isArray(stored)) {
      return { ...DEFAULT_CALCULATOR_FORM };
    }
    const form = { ...DEFAULT_CALCULATOR_FORM };
    // Selecting a coin is an explicit step on every new page load.
    // Restore editable parameters, never a previous selection or a quote.
    if (stored.orderKind === 'LIMIT' || stored.orderKind === 'MARKET') form.orderKind = stored.orderKind;
    if (stored.direction === 'LONG' || stored.direction === 'SHORT') form.direction = stored.direction;
    for (const field of TEXT_FIELDS) {
      if (typeof stored[field] === 'string') form[field] = stored[field];
    }
    return form;
  } catch {
    return { ...DEFAULT_CALCULATOR_FORM };
  }
}

export function storeCalculatorForm(storage, accountId, form) {
  if (!accountId || !form) return;
  try {
    storage?.setItem(calculatorFormStorageKey(accountId), JSON.stringify(form));
  } catch {
    // The calculator remains usable if browser storage is unavailable.
  }
}
