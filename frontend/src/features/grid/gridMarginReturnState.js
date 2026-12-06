import { gridMarginAmountError } from './gridPositionControl.js';

export const pendingMarginReturn = value => ['SUBMITTING','ACCEPTED','UNCERTAIN'].includes(value?.status);
// Optional 2nd argument `{ decimalSyntax: true }` (Demo text return-target field of ordinary LONG,
// SHORT and Neutral): the value must ALSO pass the existing strict decimal syntax of gridMarginAmountError
// (plain ASCII decimal with an optional dot fraction / exponent; no sign, comma, grouping, hex/binary/octal,
// Infinity/NaN). Only that syntax verdict is used — never its amount wording. The 3..100 inclusive bounds are
// unchanged. Existing 1-argument callers (Live / legacy number input) keep their previous result.
export const validMarginTarget = (value, options) => String(value).trim() !== ''
  && (!options?.decimalSyntax || gridMarginAmountError(value, { decimalSyntax: true }) === '')
  && Number.isFinite(Number(value)) && Number(value) >= 3 && Number(value) <= 100;
export function showMarginEstimate(value, target, options) {
  return validMarginTarget(target, options) && ['QUOTED','ANALYSIS'].includes(value?.status)
    && Number(value.targetPct) === Number(target);
}
// Every scope, input or user action retires outstanding reads of older state.
export function marginReturnRequests() {
  let generation = 0;
  return { next: () => ++generation, current: version => version === generation };
}
