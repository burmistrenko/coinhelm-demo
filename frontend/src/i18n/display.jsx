import { createElement } from 'react';
import { useTranslation } from 'react-i18next';
import { displayText } from './text.js';
export { displayText, currentLocale, optionLabel, defaultOptionLabel, displayProps } from './text.js';

function LocalizedText({ children }) {
  useTranslation();
  return displayText(children);
}
// Keep React elements, render callbacks, booleans and numeric values intact.
// Original text remains children so notification identity/deduplication never
// depends on the selected display language.
export function displayNode(value) {
  if (typeof value === 'string' && /\p{L}/u.test(value)) {
    return createElement(LocalizedText, null, value);
  }
  if (Array.isArray(value)) return value.map(displayNode);
  return value;
}
