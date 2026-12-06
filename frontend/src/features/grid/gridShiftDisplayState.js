// The last shift check can predate a confirmed BUY resume. Do not present its
// pause reason as current, or claim that the resumed ladder is already checked.
export function gridShiftDisplayState(row) {
  const state = row.grid_shift_state;
  if (row.buy_paused === false && state?.sides?.Buy?.message?.includes('BUY on pause')) {
    return { status: 'WAITING', message: 'BUY has been resumed. We are expecting a new autoshift check; previous status is outdated.' };
  }
  return state;
}
