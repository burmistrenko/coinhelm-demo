// Runs ESLint (undefined variables, duplicate keys, unreachable code) as part of the test suite.
import test from 'node:test';
import assert from 'node:assert/strict';
import { ESLint } from 'eslint';
import { FRONTEND } from './helpers.mjs';

test('source passes the static checks', async () => {
  const eslint = new ESLint({ cwd: FRONTEND });
  const results = await eslint.lintFiles(['src', 'tests', 'i18n']);
  const problems = results.flatMap(result => result.messages.map(message =>
    `${result.filePath.slice(FRONTEND.length)}:${message.line} ${message.ruleId}: ${message.message}`));
  assert.deepEqual(problems, []);
});
