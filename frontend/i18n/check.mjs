// Catalog consistency check: every message has an English source and a
// Ukrainian translation with the same interpolation slots, numbers and codes.
import fs from 'node:fs';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';

const dir = fileURLToPath(new URL('../src/i18n/', import.meta.url));
const read = name => JSON.parse(fs.readFileSync(dir + name, 'utf8'));
const sources = read('sources.json');
const catalogs = { en: read('locales/en.json'), uk: read('locales/uk.json') };
const keys = Object.keys(sources).sort();
for (const [language, catalog] of Object.entries(catalogs)) {
  assert.deepEqual(Object.keys(catalog).sort(), keys, `Key set differs: ${language}`);
}
const slots = value => [...value.matchAll(/\{\{slot\d+\}\}/g)].map(match => match[0]).sort();
const numbers = value => [...value.replace(/\{\{slot\d+\}\}/g, '').matchAll(/\d+(?:[.,]\d+)*/g)]
  .map(match => match[0].replace(',', '.')).sort();
const codes = value => [...value.matchAll(/\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b/g)].map(match => match[0]);
const comparisons = value => value.match(/<=|>=|[<>≤≥]/g) || [];
for (const key of keys) {
  const source = sources[key];
  assert.doesNotMatch(source, /\p{Script=Cyrillic}/u, `Source must be English: ${key}`);
  for (const [language, catalog] of Object.entries(catalogs)) {
    const target = catalog[key];
    assert.ok(typeof target === 'string' && target.length, `Empty ${language}: ${key}`);
    if (language === 'en') assert.doesNotMatch(target, /\p{Script=Cyrillic}/u, `Cyrillic in English: ${key}`);
    assert.deepEqual(slots(target), slots(source), `Slots ${language}: ${key}`);
    assert.deepEqual(numbers(target), numbers(source), `Numbers ${language}: ${key}`);
    assert.deepEqual(comparisons(target), comparisons(source), `Comparisons ${language}: ${key}`);
    // Exchange status aliases (e_) intentionally translate the raw code into a caption.
    if (!key.startsWith('e_')) for (const code of codes(source)) assert.ok(target.includes(code), `Native code ${code}: ${key}`);
  }
}
console.log(`Catalog check passed: ${keys.length} messages in English and Ukrainian.`);
