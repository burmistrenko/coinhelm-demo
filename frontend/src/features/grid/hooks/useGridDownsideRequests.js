// Demo only: one shared controller of original downside-protection SETTING saves per Grid
// workspace (thin binding of the shared useGridSettingRequests hook; same lifecycle as the
// auto-margin controller). Restores stored originals read-only on (re)mount/account return; never resends.
import { createGridDownsideRequests } from '../gridDownsideRequest.js';
import { useGridSettingRequests } from './useGridSettingRequests.js';

export function useGridDownsideRequests(options = {}) {
  return useGridSettingRequests({ ...options, create: createGridDownsideRequests });
}
