import i18n, { currentLocale } from './index.js';
import en from './locales/en.json' with { type: 'json' };
import uk from './locales/uk.json' with { type: 'json' };
import sources from './sources.json' with { type: 'json' };
import aliases from './aliases.json' with { type: 'json' };

export { currentLocale };
const normalize = value => value.replace(/\s+/g, ' ').trim();
const exact = new Map();
const templates = [];
const fragments = new Map();
const escapeRegExp = text => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
for (const [key, source] of Object.entries(sources)) {
  // Several keys can share one English source. Keep the first key's editorial
  // Ukrainian wording as the canonical translation.
  if (!exact.has(normalize(source))) exact.set(normalize(source), key);
  // Existing English display strings have the same stable key in both locales.
  if (aliases[key] && !exact.has(normalize(aliases[key]))) exact.set(normalize(aliases[key]), key);
  if (/\{\{slot\d+\}\}/.test(source)) {
    const names = [...source.matchAll(/\{\{(slot\d+)\}\}/g)].map(match => match[1]);
    const parts = source.split(/\{\{slot\d+\}\}/);
    const anchor = [...parts].sort((a, b) => b.length - a.length)[0];
    templates.push({ key, names, anchor, size: parts.join('').length,
      regex: new RegExp('^' + parts.map(escapeRegExp).join('([\\s\\S]*?)') + '$') });
  } else if (source.length > 3) {
    const list = fragments.get(source[0]) || [];
    list.push({ key, source }); fragments.set(source[0], list);
  }
}
for (const catalog of [en, uk]) {
  for (const [key, text] of Object.entries(catalog)) {
    if (!exact.has(normalize(text))) exact.set(normalize(text), key);
  }
}
templates.sort((a, b) => b.size - a.size);
for (const list of fragments.values()) list.sort((a, b) => b.source.length - a.source.length);
const cache = new Map();
i18n.on('languageChanged', () => cache.clear());
const word = char => Boolean(char && /[\p{L}\p{N}_]/u.test(char));

// Translation happens at the display boundary. Never feed these values back
// into account identifiers, persisted plans, comparisons or API requests.
export function displayText(value, depth = 0) {
  if (typeof value !== 'string' || !value.trim()) return value;
  const text = normalize(value);
  const key = exact.get(text);
  if (key && !/\{\{slot\d+\}\}/.test(sources[key])) {
    return value.slice(0, value.indexOf(value.trimStart())) + i18n.t(key) + (value.match(/\s+$/)?.[0] || '');
  }
  if (i18n.language === 'en' || depth > 4) return value;
  if (cache.has(value)) return cache.get(value);
  for (const template of templates) {
    if (template.anchor && !text.includes(template.anchor)) continue;
    const match = text.match(template.regex);
    if (!match) continue;
    const slots = Object.fromEntries(template.names.map((name, i) => [name, displayText(match[i + 1], depth + 1)]));
    const translated = i18n.t(template.key, slots);
    cache.set(value, translated);
    return translated;
  }
  // Composed historical messages can contain several independently supplied
  // captions. Translate known complete fragments; retain unknown native text.
  let result = '';
  for (let offset = 0; offset < text.length;) {
    const match = fragments.get(text[offset])?.find(({ source }) => text.startsWith(source, offset)
      && !(word(source[0]) && word(text[offset - 1]))
      && !(word(source.at(-1)) && word(text[offset + source.length])));
    if (match) { result += i18n.t(match.key); offset += match.source.length; }
    else { result += text[offset]; offset += 1; }
  }
  if (cache.size > 3000) cache.clear();
  cache.set(value, result);
  return result;
}

export const optionLabel = callback => (...args) => displayText(callback(...args));
export const defaultOptionLabel = option => displayText(option?.label ?? option);
export function displayProps(props) {
  if (!props || typeof props !== 'object') return props;
  const result = { ...props };
  for (const key of Object.keys(result)) {
    if (/^(label|title|description|helperText|placeholder|alt|aria-label|confirmLabel|cancelLabel|emptyText|loadingText|noOptionsText|closeText|openText|clearText|.*Label|.*Caption|.*Title|.*Description)$/.test(key)) {
      result[key] = displayText(result[key]);
    }
  }
  return result;
}
