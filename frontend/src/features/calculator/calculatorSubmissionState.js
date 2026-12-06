const PRESENTATION = {
  SUBMITTING: {
    severity: 'info',
    title: 'Entry submission is still being checked',
    message: 'The server received the request. New submission is blocked until the final result.',
  },
  ENTRY_OPEN: {
    severity: 'info',
    title: 'Entry order submitted · awaiting fill confirmation',
    message: 'The request status was restored from the server after the page was loaded.',
  },
  ACTIVE: {
    severity: 'success',
    title: 'Calculator position is active',
    message: 'The position state was restored from the server after the page was loaded.',
  },
  CLOSING_MANUAL: {
    severity: 'warning',
    title: 'Position closing is in progress',
    message: 'A new submission is blocked until the exchange result is confirmed.',
  },
  NEEDS_ATTENTION: {
    severity: 'error',
    title: 'The submission outcome needs verification',
    message: 'CoinHelm has not received an unambiguous result from the exchange and does not repeat the request so as not to create a duplicate.',
  },
  ENTRY_CANCELLED: {
    severity: 'warning',
    title: 'Entry was not created',
    message: 'The exchange confirmed that this attempt did not create an active entry order.',
  },
};

export function calculatorSubmissionPresentation(submission) {
  if (!submission || submission.symbol === '') return null;
  const presentation = PRESENTATION[submission.status];
  return presentation ? { ...presentation, blocking: Boolean(submission.blocking) } : null;
}


export function calculatorEntryNotice(order, submission, account) {
  if (!order) return null;
  const mode = account?.tradingMode === 'LIVE' ? 'LIVE' : 'Demo';
  const identity = `${account?.exchange || 'Exchange'} · ${mode} · ${order.symbol} ${order.direction} · order ${order.orderId}`;
  const current = submission?.requestId === order.requestId ? submission : null;
  const state = calculatorSubmissionPresentation(current);
  if (state) return {
    severity: state.severity,
    text: `${state.title}. ${identity}. ${current.error || state.message}`,
  };
  return {
    severity: 'info',
    text: `The ${order.orderKind === 'MARKET' ? 'Market' : 'PostOnly'} entry request has been accepted for processing. ${identity}. Awaiting status confirmation from the exchange; the position is not yet confirmed.`,
  };
}
