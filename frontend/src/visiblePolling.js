// Display refresh only. Mutation confirmation and exchange supervision are separate.
export function startVisiblePolling(task, env = {
  document, setTimeout: window.setTimeout.bind(window),
  clearTimeout: window.clearTimeout.bind(window), now: Date.now,
}) {
  let stopped = false, busy = false, timer, failures = 0, nextAt = 0;
  const clear = () => { env.clearTimeout(timer); timer = undefined; };
  const run = async () => {
    if (stopped || busy || env.document.visibilityState === 'hidden') return;
    clear();
    if (env.now() < nextAt) { timer = env.setTimeout(run, nextAt - env.now()); return; }
    busy = true;
    let delay = 10000;
    try { await task(); failures = 0; }
    catch (error) {
      failures += 1;
      delay = Math.max(Math.min(60000, 10000 * 2 ** Math.min(failures - 1, 3)), Number(error?.retryAfterMs) || 0);
    } finally {
      busy = false;
      nextAt = env.now() + delay;
      if (!stopped && env.document.visibilityState !== 'hidden') timer = env.setTimeout(run, delay);
    }
  };
  const visibility = () => { clear(); if (env.document.visibilityState !== 'hidden') run(); };
  env.document.addEventListener('visibilitychange', visibility);
  run();
  return () => { stopped = true; clear(); env.document.removeEventListener('visibilitychange', visibility); };
}


export function settledDisplayValues(results) {
  const failed = results.find((result) => result.status === 'rejected');
  if (!failed) return results.map((result) => result.value);
  const error = failed.reason instanceof Error ? failed.reason : new Error(String(failed.reason));
  error.retryAfterMs = Math.max(0, ...results.filter((result) => result.status === 'rejected')
    .map((result) => Number(result.reason?.retryAfterMs) || 0));
  throw error;
}
