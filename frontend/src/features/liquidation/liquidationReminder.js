import { positionLiquidationDistancePct } from '../dashboard/dashboardDisplay.js';

// User-configured reminder boundary; the audible warning keeps its own threshold.
export const SOUND_REMINDER_DISTANCE_PCT = 3.5;
export const COIN_STARTED_EVENT = 'coinhelm-coin-started';
export function notifyCoinStarted(accountId, symbol, eventId) {
  if (accountId && symbol && eventId) window.dispatchEvent(new CustomEvent(COIN_STARTED_EVENT, { detail: { accountId, symbol, eventId } }));
}

export function createSoundReminderLedger(storage) {
  const memory = new Map();
  const read = id => {
    if (!memory.has(id)) {
      let saved;
      try { saved = JSON.parse(storage?.getItem(`coinhelm-sound-reminders:${id}`) || 'null'); } catch { /* Storage is optional. */ }
      memory.set(id, { starts: saved?.starts || {}, near: saved?.near || {} });
    }
    return memory.get(id);
  };
  const save = id => { try { storage?.setItem(`coinhelm-sound-reminders:${id}`, JSON.stringify(read(id))); } catch { /* Keep in-memory deduplication. */ } };
  return {
    started(id, symbol, eventId) {
      const state = read(id);
      if (state.starts[symbol] === String(eventId)) return false;
      state.starts[symbol] = String(eventId); save(id); return true;
    },
    observe(id, positions) {
      const state = read(id), present = new Set(), events = [];
      for (const position of positions) {
        if (!position.symbol || !['Buy', 'Sell'].includes(position.side)) continue;
        const key = `${position.symbol}:${position.side}`;
        present.add(key);
        const distance = positionLiquidationDistancePct(position);
        // Unknown native facts must not reset a previously observed episode.
        if (distance == null) continue;
        const mark = Number(position.markPrice), liquidation = Number(position.liquidationPrice);
        const difference = position.side === 'Buy' ? mark - liquidation : liquidation - mark;
        // Compare before division so an exact 3.5% boundary is included.
        const near = difference * 100 <= mark * SOUND_REMINDER_DISTANCE_PCT;
        if (near && !state.near[key]) events.push({ symbol: position.symbol, reason: 'NEAR' });
        state.near[key] = near;
      }
      for (const key of Object.keys(state.near)) if (!present.has(key)) delete state.near[key];
      save(id); return events;
    },
    // symbols still within the reminder distance; a NEAR reminder whose positions
    // were closed or moved away is withdrawn.
    nearSymbols(id) {
      return new Set(Object.entries(read(id).near).filter(([, near]) => near).map(([key]) => key.split(':')[0]));
    },
  };
}
