// The agent rules point at real code: every repository path they quote must exist.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { REPOSITORY } from './helpers.mjs';

const RULES = path.join(REPOSITORY, 'agents');
const BACKEND = path.join(REPOSITORY, 'backend', 'src', 'coinhelm');
const files = ['AGENTS.md', ...fs.readdirSync(RULES).map(name => path.join('agents', name))];

// A quoted path is a code span with a slash or a file extension; commands and identifiers are skipped.
function quotedPaths(text) {
  return [...text.matchAll(/`([^`\s]+)`/g)].map(match => match[1])
    .filter(span => /^[\w.\-/*]+$/.test(span) && (span.includes('/') || /\.(md|py|js|jsx|mjs|json|toml|gz|sql)$/.test(span)))
    .filter(span => !span.startsWith('/run/') && !span.startsWith('/api/'));
}

function exists(span) {
  const clean = span.replace(/\/\*$/, '').replace(/\/$/, '');
  return [REPOSITORY, BACKEND].some(base => fs.existsSync(path.join(base, clean)))
    || (clean.startsWith('deploy/local') || clean === 'local-secrets');
}

test('agent rules exist and link to each other', () => {
  for (const name of ['README.md', 'security.md', 'trading-safety.md', 'data.md', 'workflow.md']) {
    assert.ok(fs.existsSync(path.join(RULES, name)), name);
  }
  for (const file of files) {
    const text = fs.readFileSync(path.join(REPOSITORY, file), 'utf8');
    for (const [, target] of text.matchAll(/\]\(([^)#]+\.md)\)/g)) {
      assert.ok(fs.existsSync(path.resolve(path.dirname(path.join(REPOSITORY, file)), target)), `${file} -> ${target}`);
    }
  }
});

test('every path quoted in the agent rules exists', () => {
  for (const file of files) {
    const text = fs.readFileSync(path.join(REPOSITORY, file), 'utf8');
    const spans = quotedPaths(text);
    for (const span of spans) assert.ok(exists(span), `${file}: ${span}`);
  }
});

test('code names quoted in the agent rules are still defined', () => {
  const backend = fs.readdirSync(BACKEND, { recursive: true }).filter(name => name.endsWith('.py'))
    .map(name => fs.readFileSync(path.join(BACKEND, name), 'utf8')).join('\n');
  const frontend = fs.readFileSync(path.join(REPOSITORY, 'frontend', 'src', 'features', 'grid', 'components', 'GridOperationsProvider.jsx'), 'utf8');
  for (const name of ['masked_secret', 'verify_login_password', 'DemoReadOnlyMiddleware', 'hash_refresh_token', 'enableWithdrawals']) {
    assert.match(backend, new RegExp(`\\b${name}\\b`), name);
  }
  assert.match(frontend, /export default function GridOperationsProvider/);
  assert.match(backend, /samesite="strict"/);
  assert.match(backend, /httponly=True/);
});
