export const lifebuoyCancelLabel = (status) => status === 'QUOTED' ? 'Cancel calculation'
  : 'Cancel pair';

export const lifebuoyFinal = (status) => ['DONE', 'STOPPED'].includes(status);

export function lifebuoyFeedback(result) {
  if (!result || result.cancelRequested || result.stopRequested || result.status === 'QUOTED') return null;
  if (result.status === 'STOPPED' || result.buySubmissionStatus === 'ABORTED') return {
    severity: 'warning', title: 'The launch of the pair has been stopped.',
    message: result.buySubmissionMessage || result.message || "Check the reason for the stop in the pair's history.",
  };
  if (result.status === 'SELL_OPEN' || (result.status === 'BUY_PENDING' && result.buySubmissionStatus === 'DONE')) return {
    severity: 'success', title: 'The pair has been successfully launched.',
    message: result.status === 'SELL_OPEN' ? 'Waiting for the SELL to fill.' : 'BUY submitted. Monitoring the BUY → SELL sequence.',
  };
  if (['STARTING', 'BUY_PENDING', 'SELL_SUBMITTING', 'BLOCKED'].includes(result.status)) return {
    severity: result.status === 'BLOCKED' || result.buySubmissionStatus === 'UNCERTAIN' ? 'warning' : 'info',
    title: 'We check the launch of the pair.', message: result.buySubmissionMessage || result.message || 'We are waiting for confirmation. There is no need to restart the pair.',
  };
  return null;
}

export const lifebuoyStatusLabel = (status) => ({
  QUOTED: 'The calculation is ready for verification', STARTING: 'Checking the launch',
  BUY_PENDING: 'Waiting for the active cell BUY to fill.', SELL_SUBMITTING: 'Checking the confirmation of sale',
  SELL_OPEN: 'Waiting for the active cell SELL to fill.', BLOCKED: 'Reconciliation with the exchange is required',
  DONE: 'The pair is complete', STOPPED: 'Launch stopped',
}[status] || 'Checking status');

export const lifebuoyShortStatus = (pair) => pair.cancelRequested && pair.workflowStatus !== 'STOPPED'
  ? 'Canceling · awaiting exchange confirmation' : ({
    BUY_PENDING: 'We are waiting for BUY', SELL_OPEN: 'We are waiting for SELL', STARTING: 'Starting',
    SELL_SUBMITTING: 'Checking SELL', BLOCKED: 'Reconciliation needed',
    DONE: 'Completed', STOPPED: 'Canceled',
  }[pair.workflowStatus] || 'Checking status');

// Cancelled sessions remain in the cycle report, never in the working selector.
// A blocked or cancelling session is still actionable and must not disappear.
export function lifebuoyPairGroups(pairs, result) {
  const rows = pairs.map(pair => pair.pairId === result?.sessionId
    ? { ...pair, workflowStatus: result.status, cancelRequested: result.cancelRequested } : pair);
  return {
    active: rows.filter(pair => !['DONE', 'STOPPED', 'QUOTED'].includes(pair.workflowStatus)),
    completed: rows.filter(pair => pair.workflowStatus === 'DONE'),
  };
}

const savedInput = (value) => value == null ? '' : String(value).replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1');

export function lifebuoyDefaults(row) {
  return {
    quantity: savedInput(row.quantity_per_cell),
    buyPrice: '', sellPrice: '', useExistingMargin: true,
    minimumNet: savedInput(row.min_net_profit_usdt),
    maxCapitalUsdt: '',
  };
}

export function validLifebuoyInput(values) {
  return ['quantity', 'buyPrice', 'sellPrice', 'maxCapitalUsdt'].every((k) => String(values[k] ?? '').trim() && Number(values[k]) > 0 && Number.isFinite(Number(values[k])))
    && Number(values.sellPrice) > Number(values.buyPrice)
    && String(values.minimumNet ?? '').trim() && Number(values.minimumNet) >= 0 && Number.isFinite(Number(values.minimumNet));
}
