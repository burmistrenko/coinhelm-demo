// Display rules behind the demo: what a visitor sees for the committed demo data and placeholder account.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { FRONTEND, REPOSITORY } from './helpers.mjs';
import { gridCloseMethodLabel } from '../src/features/grid/gridStatus.js';
import { GRID_OPERATIONS_POLL_MS, gridOperationsPollDelay } from '../src/features/grid/gridOperations.js';
import { reportFees } from '../src/features/reports/analysisReports.js';
import { gridClockNow, gridWorkingDuration } from '../src/features/grid/gridWorkingTime.js';
import { setDemoState } from '../src/api/demoMode.js';
import {
  filterOpenOrders, formatOpenOrderCreatedAt, formatOpenOrderDistance, openOrderTargetPrice, sortOpenOrdersByDistance,
} from '../src/features/dashboard/dashboardDisplay.js';

const DEMO = path.join(REPOSITORY, 'deploy', 'demo');
const demoRows = zlib.gunzipSync(fs.readFileSync(path.join(DEMO, 'closed_grids.jsonl.gz')))
  .toString('utf8').split('\n').filter(Boolean).map(line => JSON.parse(line));
const snapshot = JSON.parse(fs.readFileSync(path.join(DEMO, 'account_snapshot.json'), 'utf8'));

test('every completion reason in the demo data reads as words, not an internal code', () => {
  const reasons = new Set(demoRows.map(item => item.row.close_method).filter(Boolean));
  assert.ok(reasons.size > 3);
  for (const reason of reasons) {
    const label = gridCloseMethodLabel(reason);
    assert.notEqual(label, reason, reason);
    assert.doesNotMatch(label, /^[A-Z_]+$/, reason);
  }
});

test('an unknown completion reason falls back to the code, then to the given fallback', () => {
  assert.equal(gridCloseMethodLabel('SOMETHING_NEW'), 'SOMETHING_NEW');
  assert.equal(gridCloseMethodLabel(null, 'STOPPED'), 'STOPPED');
  assert.equal(gridCloseMethodLabel(undefined), '—');
});

test('fees are rounded per asset', () => {
  assert.equal(reportFees({ USDT: '7.04335573' }), '7.04 USDT');
  assert.equal(reportFees({ BNB: '0.00123456789' }), '0.001235 BNB');
  assert.equal(reportFees({ USDT: '1.5', BNB: '0.0002' }), '1.50 USDT + 0.0002 BNB');
  assert.equal(reportFees({}), '—');
  assert.equal(reportFees(null), '—');
});

test('Grid operation status is polled fast only while something is in flight', () => {
  assert.equal(gridOperationsPollDelay(), GRID_OPERATIONS_POLL_MS.idle);
  assert.equal(gridOperationsPollDelay({ items: [{ symbol: 'XRPUSDT' }] }), GRID_OPERATIONS_POLL_MS.busy);
  assert.equal(gridOperationsPollDelay({ pending: [{ symbol: 'XRPUSDT' }] }), GRID_OPERATIONS_POLL_MS.busy);
  assert.ok(GRID_OPERATIONS_POLL_MS.idle >= 5 * GRID_OPERATIONS_POLL_MS.busy);
});

test('open order time accepts exchange seconds and milliseconds and splits into date and time', () => {
  const millis = formatOpenOrderCreatedAt('1796551800000');
  assert.equal(formatOpenOrderCreatedAt('1796551800'), millis);
  assert.equal(millis.split(', ').length, 2);
  assert.equal(formatOpenOrderCreatedAt(''), '—');
  assert.equal(formatOpenOrderCreatedAt('not a date'), '—');
});

test('open order distance shows direction and magnitude to the order price', () => {
  assert.equal(formatOpenOrderDistance('0.0465', '0.0480'), '↓ 3.125%');
  assert.equal(formatOpenOrderDistance('0.131', '0.125'), '↑ 4.8%');
  assert.equal(formatOpenOrderDistance('60', '60'), 'At the level');
  assert.equal(formatOpenOrderDistance('', '60'), '—');
  assert.equal(openOrderTargetPrice({ price: '0', triggerPrice: '57.8' }), 57.8);
});

test('placeholder open orders sort by distance and filter by coin', () => {
  const orders = snapshot.BYBIT['open-orders'].openOrders;
  const nearest = sortOpenOrdersByDistance(orders, 'asc');
  const distances = nearest.map(order => Math.abs(openOrderTargetPrice(order) / Number(order.currentPrice) - 1));
  assert.deepEqual(distances, [...distances].sort((a, b) => a - b));
  assert.deepEqual(sortOpenOrdersByDistance(orders, 'desc').map(order => order.orderId), nearest.map(order => order.orderId).reverse());
  assert.ok(filterOpenOrders(orders, { symbol: 'SOLUSDT' }).every(order => order.symbol === 'SOLUSDT'));
  assert.equal(sortOpenOrdersByDistance(orders, ''), orders);
});

test('every icon referenced by index.html ships in public/', () => {
  const html = fs.readFileSync(path.join(FRONTEND, 'index.html'), 'utf8');
  const icons = [...html.matchAll(/<link rel="(?:icon|apple-touch-icon)" href="\/([^"]+)"/g)].map(match => match[1]);
  assert.deepEqual(icons.sort(), ['apple-touch-icon.png', 'favicon.ico', 'favicon.svg']);
  for (const icon of icons) assert.ok(fs.statSync(path.join(FRONTEND, 'public', icon)).size > 0, icon);
});

test('in the demo the running time of a Grid stops when the data was captured', () => {
  const started = '2026-12-06T17:38:00Z';
  setDemoState({ enabled: true, guestEmail: 'demo@coinhelm.app', guestPassword: 'x', snapshotAt: '2026-12-06T17:56:00+00:00' });
  assert.equal(gridClockNow(), Date.parse('2026-12-06T17:56:00Z'));
  assert.equal(gridWorkingDuration(started), '18 min');
  assert.equal(gridWorkingDuration(started, '2026-12-06T19:40:00Z'), '2 h 2 min');
  setDemoState(null);
  assert.ok(Math.abs(gridClockNow() - Date.now()) < 1000);
});
