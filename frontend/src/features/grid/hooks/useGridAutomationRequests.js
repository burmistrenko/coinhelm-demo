// Demo only: one shared controller of original Grid automation SETTING saves (both switches) per Grid
// workspace. Thin binding of the shared useGridSettingRequests hook (same lifecycle as the/0217/0228
// controllers): restores stored originals read-only on (re)mount/account return; never resends except the
// existing busy-only retry of the SAME original inside one explicit send. The receipt callback is kept in a
// feature-local ref, so the controller (created once) always calls the LATEST parent projection.
import { useRef } from 'react';
import { createGridAutomationRequests } from '../gridAutomationRequest.js';
import { useGridSettingRequests } from './useGridSettingRequests.js';

export function useGridAutomationRequests({ onReceipt, saveOptions, ...options } = {}) {
  const receiptRef = useRef(null);
  receiptRef.current = onReceipt;
  return useGridSettingRequests({
    ...options,
    create: (controllerOptions) => createGridAutomationRequests({
      ...controllerOptions, saveOptions,
      onReceipt: (op, step) => receiptRef.current?.(op, step),
    }),
  });
}
