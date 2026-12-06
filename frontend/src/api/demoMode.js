// Read-only demo mode, reported by the server at GET /api/demo.
// In demo mode the client refuses state-changing requests before sending them;
// the server enforces the same rule independently.

export const DEMO_READ_ONLY_MESSAGE = 'This is a read-only demo. Changes are disabled.';
export const DEMO_READ_ONLY_CODE = 'DEMO_READ_ONLY';
const ALLOWED_WRITES = new Set(['/api/auth/login', '/api/auth/refresh', '/api/auth/logout', '/api/auth/session']);
const DISABLED = Object.freeze({ enabled: false });

let state = DISABLED;

export function setDemoState(info) {
  state = info?.enabled
    ? Object.freeze({
      enabled: true,
      guestEmail: String(info.guestEmail || ''),
      guestPassword: String(info.guestPassword || ''),
      snapshot: String(info.snapshot || ''),
      snapshotAt: String(info.snapshotAt || ''),
    })
    : DISABLED;
  return state;
}

export const demoState = () => state;

export function demoBlocksRequest(path, method = 'GET') {
  if (!state.enabled) return false;
  if (['GET', 'HEAD', 'OPTIONS'].includes(String(method).toUpperCase())) return false;
  return !ALLOWED_WRITES.has(String(path).split('?')[0]);
}

export function demoReadOnlyError() {
  const error = new Error(DEMO_READ_ONLY_MESSAGE);
  error.code = DEMO_READ_ONLY_CODE;
  error.status = 405;
  return error;
}
