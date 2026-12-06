import { createSoundReminderLedger } from './liquidationReminder.js';
import { isLiquidationWarning } from '../dashboard/dashboardDisplay.js';
import { createLiquidationAudio, startLiquidationAlarm } from './liquidationAlarm.js';

// Lives for the signed-in app lifetime, independently of routed pages.
export function createLiquidationMonitor({ fetchPositions, createAudio = createLiquidationAudio, timers = globalThis, reminderStorage }) {
  let accounts = {};
  let watched = null;
  let reminderSequence = 0;
  const reminders = createSoundReminderLedger(reminderStorage);
  let audio = null;
  let alarmStop = null;
  let disposed = false;
  let unlocking = null;
  const listeners = new Set();
  const versions = new Map();
  const inFlight = new Set();
  const publish = () => { for (const listener of listeners) listener(accounts); };
  const put = (id, patch) => { accounts = { ...accounts, [id]: { ...accounts[id], ...patch } }; publish(); };
  const stopAudio = () => { alarmStop?.(); alarmStop = null; audio?.dispose(); audio = null; };
  const danger = () => Object.values(accounts).some(row => row.enabled && row.positions?.some(isLiquidationWarning));
  const audioFailure = (failure) => {
    stopAudio();
    accounts = Object.fromEntries(Object.entries(accounts).map(([id, row]) => [id, { ...row, enabled: false, error: row.enabled ? failure.message : row.error }]));
    publish();
  };
  const reconcile = () => {
    if (!danger()) { alarmStop?.(); alarmStop = null; return; }
    if (alarmStop || !audio) return;
    // Install the timer only once per warning episode, not per fresh snapshot.
    const play = () => { try { audio?.play(); } catch (failure) { audioFailure(failure); } };
    const cancel = startLiquidationAlarm(play, timers);
    if (audio && danger()) alarmStop = cancel;
    else cancel();
  };
  const disable = (id) => {
    versions.set(id, (versions.get(id) || 0) + 1);
    put(id, { enabled: false, error: '' });
    reconcile();
    if (!Object.values(accounts).some(row => row.enabled)) stopAudio();
  };
  const refresh = async (id) => {
    if (disposed || (!accounts[id]?.enabled && watched !== id) || inFlight.has(id)) return;
    const version = versions.get(id);
    inFlight.add(id);
    try {
      const snapshot = await fetchPositions(id);
      if (disposed || (!accounts[id]?.enabled && watched !== id) || versions.get(id) !== version) return;
      if (snapshot?.exchangeAccount?.id !== id || !Array.isArray(snapshot.positions)) throw new Error('Could not confirm which account the position data belongs to.');
      const events = reminders.observe(id, snapshot.positions);
      const previous = accounts[id]?.reminder;
      const near = reminders.nearSymbols(id);
      const kept = previous?.reason === 'NEAR' ? previous.symbols.filter(symbol => near.has(symbol)) : null;
      const withdrawn = kept && !kept.length ? { reminder: null }
        : kept && kept.length !== previous.symbols.length ? { reminder: { ...previous, symbols: kept } } : {};
      // While the alarm is off, the only stored error is an audio enable/playback
      // failure (reads record errors only when enabled; disable clears). A successful
      // positions read does not prove audio works, so keep that error until an explicit
      // successful enable or a disable clears it.
      put(id, { positions: snapshot.positions, error: accounts[id]?.enabled ? '' : (accounts[id]?.error || ''), ...withdrawn, ...(!accounts[id]?.enabled && events.length ? { reminder: { id: ++reminderSequence, symbols: events.map(event => event.symbol), reason: 'NEAR' } } : {}) });
      reconcile();
    } catch (failure) {
      if (!disposed && accounts[id]?.enabled && versions.get(id) === version) put(id, { error: failure.message });
      // Failed reads retain the last confirmed warning and its timer.
    } finally { inFlight.delete(id); }
  };
  return {
    activate() { disposed = false; },
    getSnapshot: () => accounts,
    subscribe(listener) { listeners.add(listener); return () => listeners.delete(listener); },
    async enable(id, initialPositions) {
      if (!id || disposed) return;
      const version = (versions.get(id) || 0) + 1; versions.set(id, version);
      try {
        if (!audio) {
          audio = createAudio();
          const selected = audio;
          unlocking = selected.unlock();
        }
        const selected = audio;
        await unlocking;
        if (disposed || audio !== selected || versions.get(id) !== version) return;
        if (!danger() && !(initialPositions || accounts[id]?.positions || []).some(isLiquidationWarning)) selected.play(true);
        put(id, { ...(initialPositions ? { positions: initialPositions } : {}), enabled: true, error: '', reminder: null });
        reconcile();
        await refresh(id);
      } catch (failure) {
        if (disposed || versions.get(id) !== version) return;
        put(id, { enabled: false, error: failure.message });
        if (!Object.values(accounts).some(row => row.enabled)) stopAudio();
      }
    },
    disable,
    watch(id) { if (watched !== id) { if (watched) versions.set(watched, (versions.get(watched) || 0) + 1); versions.set(id, (versions.get(id) || 0) + 1); } watched = id || null; if (id && !accounts[id]) put(id, {}); if (id) void refresh(id); },
    coinStarted(id, symbol, eventId) {
      if (id && symbol && eventId && reminders.started(id, symbol, eventId) && !accounts[id]?.enabled) put(id, { reminder: { id: ++reminderSequence, symbols: accounts[id]?.reminder?.eventId === String(eventId) ? [...new Set([...accounts[id].reminder.symbols, symbol])] : [symbol], reason: 'START', eventId: String(eventId) } });
    },
    dismissReminder(id) { put(id, { reminder: null }); },
    refresh,
    poll() { return Promise.all(Object.keys(accounts).filter(id => accounts[id].enabled || watched === id).map(refresh)); },
    removeMissing(ids) {
      for (const id of Object.keys(accounts)) if (!ids.includes(id)) { disable(id); const next = { ...accounts }; delete next[id]; accounts = next; }
      publish();
    },
    dispose() { disposed = true; for (const id of versions.keys()) versions.set(id, versions.get(id) + 1); stopAudio(); listeners.clear(); accounts = {}; },
  };
}
