// Demo only: one shared controller of original auto-margin SETTING saves per Grid workspace,
// used by every caller (protection window and Lifebuoy). The controller lives in a ref (stable identity);
// re-render is requested only while mounted (detach() on unmount, so no setState after unmount). Stored
// originals are restored and read read-only whenever this workspace shows a Demo account. Never resends.
// `refresh` must resolve to the fresh Grid state it loaded (null when it failed or was superseded); the
// controller claims "current" only from that returned state, never from React state. The view context
// (trading mode + account, read from the latest render) is captured by the controller when a send/read
// starts and must be unchanged when the reply arrives and across the refresh; otherwise nothing is
// refreshed, announced or returned (the record stays stored, or is released by its own exact proof).
// thin binding of the shared useGridSettingRequests hook (same options and behaviour).
import { createGridAutoMarginRequests } from '../gridAutoMarginRequest.js';
import { useGridSettingRequests } from './useGridSettingRequests.js';

export function useGridAutoMarginRequests(options = {}) {
  return useGridSettingRequests({ ...options, create: createGridAutoMarginRequests });
}
