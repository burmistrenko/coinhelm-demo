// Read-only demo mode on the client side.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  DEMO_READ_ONLY_CODE, DEMO_READ_ONLY_MESSAGE, demoBlocksRequest, demoState, setDemoState,
} from '../src/api/demoMode.js';
import { createAccountApi } from '../src/api/client.js';

const DEMO = { enabled: true, guestEmail: 'demo@coinhelm.app', guestPassword: 'guest-pass', snapshot: '2026-12-06', snapshotAt: '2026-12-06T17:56:00+00:00' };

test('demo mode is off unless the server reports it', () => {
  assert.equal(setDemoState(null).enabled, false);
  assert.equal(setDemoState({ enabled: false, guestEmail: 'x' }).enabled, false);
  assert.equal(demoBlocksRequest('/api/grid/multi', 'POST'), false);
});

test('demo state keeps only the public guest fields', () => {
  const state = setDemoState({ ...DEMO, extra: 'ignored' });
  assert.deepEqual({ ...state }, DEMO);
  assert.equal(demoState(), state);
  assert.ok(Object.isFrozen(state));
  setDemoState(null);
});

test('in demo mode only reads and session requests pass', () => {
  setDemoState(DEMO);
  for (const method of ['GET', 'get', 'HEAD', 'OPTIONS']) assert.equal(demoBlocksRequest('/api/grid/multi', method), false);
  for (const path of ['/api/auth/login', '/api/auth/refresh', '/api/auth/logout', '/api/auth/session']) {
    assert.equal(demoBlocksRequest(path, 'POST'), false, path);
  }
  for (const [path, method] of [['/api/grid/multi/start', 'POST'], ['/api/profile/exchange-accounts', 'POST'],
    ['/api/market/workspace', 'PUT'], ['/api/profile/module-accounts/GRID', 'DELETE'], ['/api/auth/change-password', 'POST']]) {
    assert.equal(demoBlocksRequest(path, method), true, `${method} ${path}`);
  }
  setDemoState(null);
});

test('the API client refuses a write in demo mode without sending it', async () => {
  setDemoState(DEMO);
  const originalFetch = globalThis.fetch;
  let sent = 0;
  globalThis.fetch = async () => { sent += 1; throw new Error('must not be called'); };
  try {
    await assert.rejects(createAccountApi('account-1').saveMarketWorkspace({ symbols: [] }), (error) => {
      assert.equal(error.code, DEMO_READ_ONLY_CODE);
      assert.equal(error.status, 405);
      assert.equal(error.message, DEMO_READ_ONLY_MESSAGE);
      return true;
    });
    assert.equal(sent, 0);
  } finally {
    globalThis.fetch = originalFetch;
    setDemoState(null);
  }
});

test('first-visit notices are shown once and survive unavailable storage', async () => {
  const { DEMO_INTRO_KEY, COOKIE_NOTICE_KEY, markNoticeSeen, noticeSeen, snapshotDay } = await import('../src/app/demoIntro.js');
  const store = new Map();
  const storage = { getItem: key => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) };
  assert.equal(noticeSeen(DEMO_INTRO_KEY, storage), false);
  markNoticeSeen(DEMO_INTRO_KEY, storage);
  assert.equal(noticeSeen(DEMO_INTRO_KEY, storage), true);
  assert.equal(noticeSeen(COOKIE_NOTICE_KEY, storage), false, 'each notice has its own flag');
  const broken = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('denied'); } };
  assert.equal(noticeSeen(DEMO_INTRO_KEY, broken), false);
  assert.doesNotThrow(() => markNoticeSeen(DEMO_INTRO_KEY, broken));
  assert.equal(noticeSeen(DEMO_INTRO_KEY, null), false);
  assert.match(snapshotDay('2026-12-06T17:56:00+00:00'), /2026/);
  assert.doesNotMatch(snapshotDay('2026-12-06T17:56:00+00:00'), /:/, 'day only, no time');
  assert.equal(snapshotDay('', '2026-12-06'), '2026-12-06');
});
