const BUSY = 'The bot completes the current operation. Repeat the change after a few seconds.';
export async function saveGridAutomation(api, payload, active, { now = Date.now, wait = ms => new Promise(resolve => setTimeout(resolve, ms)), limitMs = 120000 } = {}) {
  const until = now() + limitMs;
  while (active()) {
    try { return await api.setGridAutomationControls(payload); }
    catch (error) {
      // This exact refusal occurs before any write. Never replay a timeout,
      // network failure, revision conflict, or an uncertain server response.
      if (error.message !== BUSY) throw error;
      if (now() >= until) throw new Error('The bot is still busy. The setting has not been changed. Repeat after the operation is completed.');
      await wait(Math.min(1000, until - now()));
    }
  }
  throw new Error('The account or cycle has changed. The wait has been canceled.');
}
