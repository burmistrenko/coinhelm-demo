// Demo only: one shared controller of original BUY-streak limit SETTING saves per Grid workspace
// (thin binding of the shared useGridSettingRequests hook; same lifecycle as the
// controllers). Restores stored originals read-only on (re)mount/account return; never resends.
import { createGridBuyStreakRequests } from '../gridBuyStreakRequest.js';
import { useGridSettingRequests } from './useGridSettingRequests.js';

export function useGridBuyStreakRequests(options = {}) {
  return useGridSettingRequests({ ...options, create: createGridBuyStreakRequests });
}
