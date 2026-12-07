// First-visit notices of the read-only demo: what the demo shows and which cookies it uses.
// Each is shown once per browser; the flag lives in local storage, which can be unavailable.
export const DEMO_INTRO_KEY = 'coinhelm.demo-intro.v1';
export const COOKIE_NOTICE_KEY = 'coinhelm.cookie-notice.v1';
export const DEMO_INTRO_EVENT = 'coinhelm:demo-intro';
export const SOURCE_CODE_URL = 'https://github.com/burmistrenko/coinhelm-demo';

function browserStorage() {
  try { return globalThis.window?.localStorage ?? null; } catch { return null; }
}

export function noticeSeen(key, storage = browserStorage()) {
  try { return storage?.getItem(key) === 'seen'; } catch { return false; }
}

export function markNoticeSeen(key, storage = browserStorage()) {
  try { storage?.setItem(key, 'seen'); } catch { /* Private mode: the notice shows again next visit. */ }
}

// The day the demo data was captured, in the reader's locale and time zone.
export function snapshotDay(snapshotAt, fallback = '') {
  const time = Date.parse(snapshotAt || '');
  if (!Number.isFinite(time)) return fallback;
  return new Date(time).toLocaleDateString('en-US', { dateStyle: 'medium' });
}
