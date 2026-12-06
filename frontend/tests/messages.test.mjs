// Display helpers whose behaviour depends on exact message wording.
import test from 'node:test';
import assert from 'node:assert/strict';
import { formatLiquidationDistance } from '../src/features/dashboard/dashboardDisplay.js';
import { gridOperationNoticeMessage } from '../src/features/grid/gridOperations.js';

// GridPage and NeutralGridFacts strip this prefix to show only the distance value.
const stripPrefix = text => text.replace(/^Distance to liquidation:? /, '');

test('liquidation distance wording', () => {
  assert.equal(formatLiquidationDistance(null), 'Distance unknown');
  assert.equal(formatLiquidationDistance(0), 'Mark Price reached the level');
  assert.equal(formatLiquidationDistance(0.005), 'Distance to liquidation < 0.01%');
  assert.match(formatLiquidationDistance(4.2), /^Distance to liquidation: 4[.,]2/);
});

test('liquidation distance prefix can be stripped for compact cells', () => {
  assert.match(stripPrefix(formatLiquidationDistance(4.2)), /^4[.,]2/);
  assert.equal(stripPrefix(formatLiquidationDistance(0.005)), '< 0.01%');
});

test('operation notices drop the trailing resubmission sentence', () => {
  assert.equal(gridOperationNoticeMessage('Canceling the selected order. Resubmission is blocked.'), 'Canceling the selected order.');
  assert.equal(gridOperationNoticeMessage('Waiting for the SHORT price change. Resending is blocked.'), 'Waiting for the SHORT price change.');
  assert.equal(gridOperationNoticeMessage('Nothing to strip.'), 'Nothing to strip.');
  assert.equal(gridOperationNoticeMessage(), '');
});
