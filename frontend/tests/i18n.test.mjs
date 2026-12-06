// Runtime translation: English source text, Ukrainian display wording.
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { FRONTEND } from './helpers.mjs';
import i18n, { SUPPORTED_LANGUAGES, savedLanguage } from '../src/i18n/index.js';
import { displayText, currentLocale } from '../src/i18n/text.js';

test('supported languages are English and Ukrainian, English by default', () => {
  assert.deepEqual(SUPPORTED_LANGUAGES, ['en', 'uk']);
  assert.equal(savedLanguage({ getItem: () => null }), 'en');
  assert.equal(savedLanguage({ getItem: () => 'ru' }), 'en');
  assert.equal(savedLanguage({ getItem: () => 'uk' }), 'uk');
});

test('catalog check passes', () => {
  const output = execFileSync(process.execPath, ['i18n/check.mjs'], { cwd: FRONTEND, encoding: 'utf8' });
  assert.match(output, /Catalog check passed/);
});

test('English is shown as written; Ukrainian is translated, including templates', async () => {
  await i18n.changeLanguage('en');
  assert.equal(currentLocale(), 'en-US');
  assert.equal(displayText('Add account'), 'Add account');
  assert.equal(displayText('Distance to liquidation: 4.2%'), 'Distance to liquidation: 4.2%');

  await i18n.changeLanguage('uk');
  assert.equal(currentLocale(), 'uk-UA');
  assert.equal(displayText('Add account'), 'Додати акаунт');
  assert.equal(displayText('  Retry  '), '  Повторити  ');
  assert.equal(displayText('Distance to liquidation: 4.2%'), 'Відстань до ліквідації 4.2%');
  await i18n.changeLanguage('en');
});

test('unknown text and non-strings pass through unchanged', async () => {
  await i18n.changeLanguage('uk');
  assert.equal(displayText('BTCUSDT'), 'BTCUSDT');
  assert.equal(displayText(42), 42);
  assert.equal(displayText(''), '');
  await i18n.changeLanguage('en');
});
