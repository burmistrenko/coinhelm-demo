const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// Account-scoped identity storage shared by Demo cycle-policy and stop recovery.
export function commandRequestStorage(prefix, validate) {
  const read = (accountId, storage) => {
    try {
      storage ??= window.sessionStorage;
      const saved = JSON.parse(storage.getItem(prefix + accountId));
      if (saved?.accountId === accountId && uuid.test(saved.requestId) && uuid.test(saved.runId) && validate(saved)) return saved;
    } catch { /* Missing/unavailable storage does not create an operation. */ }
    return null;
  };
  const save = (operation, storage) => {
    try { storage ??= window.sessionStorage; storage.setItem(prefix + operation.accountId, JSON.stringify(operation)); return true; }
    catch { return false; }
  };
  const clear = (operation, storage) => {
    try {
      storage ??= window.sessionStorage;
      if (read(operation.accountId, storage)?.requestId === operation.requestId) storage.removeItem(prefix + operation.accountId);
    } catch { /* Never remove another request when storage is unavailable. */ }
  };
  return { read, save, clear };
}

// account + coin scoped storage of ONE immutable original per slot (same algorithm as the
// TP/SL original storage). `valid(op)` validates a stored original; `same(a, b)` compares two originals' bound
// intent (the server command number is NOT part of the intent). `storage` may be a Storage, a function returning
// one (evaluated inside the try, a browser can throw on access) or omitted (globalThis.localStorage).
// Existing commandRequestStorage callers are unaffected.
export function symbolRequestStorage(prefix, { valid, same }) {
  const plain = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
  const resolve = (storage) => {
    const target = typeof storage === 'function' ? storage() : (storage ?? globalThis.localStorage);
    if (!target || typeof target.getItem !== 'function' || typeof target.setItem !== 'function'
      || typeof target.removeItem !== 'function') throw new Error('storage unavailable');
    return target;
  };
  // Raw per-account map; other coins' entries are kept untouched even if this code cannot read them.
  const rawAll = (accountId, target) => {
    const raw = target.getItem(prefix + accountId);
    if (raw == null) return {};
    const saved = JSON.parse(raw);
    if (!plain(saved)) throw new Error('unreadable');
    return saved;
  };
  // { state: 'NONE' | 'PENDING' | 'UNREADABLE' | 'UNAVAILABLE', op }
  const read = (accountId, symbol, storage) => {
    let target;
    try { target = resolve(storage); } catch { return { state: 'UNAVAILABLE', op: null }; }
    try {
      const saved = rawAll(accountId, target);
      if (!(symbol in saved)) return { state: 'NONE', op: null };
      const op = saved[symbol];
      if (valid(op) && op.accountId === accountId && op.symbol === symbol) return { state: 'PENDING', op };
    } catch { /* fall through: something is stored but cannot be read */ }
    return { state: 'UNREADABLE', op: null };
  };
  // Writes `op` only into an empty slot. Over an existing entry it may ONLY record the command number of the
  // exact same original intent (null -> n); the stored intent is immutable. Verified by reading it back.
  const save = (op, storage) => {
    try {
      if (!valid(op)) return false;
      const target = resolve(storage);
      const all = rawAll(op.accountId, target);
      const existing = all[op.symbol];
      let next = op;
      if (existing !== undefined) {
        if (!valid(existing) || !same(existing, op)) return false;
        if (existing.commandId != null && existing.commandId !== op.commandId) return false;
        next = { ...existing, commandId: op.commandId ?? existing.commandId ?? null };
      }
      target.setItem(prefix + op.accountId, JSON.stringify({ ...all, [op.symbol]: next }));
      const back = read(op.accountId, op.symbol, target);
      return back.state === 'PENDING' && JSON.stringify(back.op) === JSON.stringify(next);
    } catch { return false; }
  };
  // Whether this exact identity is still stored: 'YES' | 'NO' | 'UNKNOWN' (storage unreadable).
  const stored = (op, storage) => {
    try { return rawAll(op.accountId, resolve(storage))[op.symbol]?.requestId === op.requestId ? 'YES' : 'NO'; }
    catch { return 'UNKNOWN'; }
  };
  // Clears ONLY the matching identity, never a newer/other one. true = verified not stored any more.
  const clear = (op, storage) => {
    try {
      const target = resolve(storage);
      const all = rawAll(op.accountId, target);
      if (all[op.symbol]?.requestId === op.requestId) {
        delete all[op.symbol];
        if (Object.keys(all).length) target.setItem(prefix + op.accountId, JSON.stringify(all));
        else target.removeItem(prefix + op.accountId);
      }
      return stored(op, target) === 'NO';
    } catch { return false; }
  };
  return { read, save, clear, stored };
}
