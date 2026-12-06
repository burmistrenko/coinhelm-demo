import { currentLocale } from './index.js';

// Deferred construction prevents module-level formatters from keeping the
// previous language. Precision and rounding options stay with each consumer.
export const localizedNumberFormat = options => ({
  format: value => new Intl.NumberFormat(currentLocale(), options).format(value),
});
