// The interface ships in English (source) and Ukrainian; no Russian anywhere in the repository.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { REPOSITORY, walk } from './helpers.mjs';

const UKRAINIAN_CATALOG = path.join('frontend', 'src', 'i18n', 'locales', 'uk.json');
const TEXT_FILE = /\.(js|jsx|mjs|py|sql|md|json|html|toml|yml|yaml|sh|example)$|Dockerfile$|Makefile$/;
const SCANNED = ['README.md', 'docs', 'backend/src', 'backend/migrations', 'backend/tests', 'frontend/src', 'frontend/i18n', 'frontend/tests', 'deploy', 'scripts'];

test('Cyrillic text appears only in the Ukrainian catalog', () => {
  const offenders = [];
  for (const entry of SCANNED) {
    const full = path.join(REPOSITORY, entry);
    if (!fs.existsSync(full)) continue;
    const files = fs.statSync(full).isFile() ? [full] : walk(full, file => TEXT_FILE.test(file));
    for (const file of files) {
      const relative = path.relative(REPOSITORY, file);
      if (relative === UKRAINIAN_CATALOG || relative.startsWith(path.join('frontend', 'tests'))) continue;
      const lines = fs.readFileSync(file, 'utf8').split('\n');
      lines.forEach((line, index) => { if (/\p{Script=Cyrillic}/u.test(line)) offenders.push(`${relative}:${index + 1}`); });
    }
  }
  assert.deepEqual(offenders, []);
});

test('Russian-only letters are absent even from the Ukrainian catalog', () => {
  const catalog = fs.readFileSync(path.join(REPOSITORY, UKRAINIAN_CATALOG), 'utf8');
  assert.doesNotMatch(catalog, /[ЫыЭэЁёЪъ]/);
});
