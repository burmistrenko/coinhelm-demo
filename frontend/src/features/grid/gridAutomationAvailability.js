export function gridAutomationSetupDisabledReason({ busy, operationLocked, symbols }) {
  if (operationLocked || busy) return 'Wait for the current grid operation to complete.';
  const selected = symbols.filter(row => row.enabled);
  if (!selected.length) return 'Select a coin to configure Grid automation.';
  if (selected.every(row => row.sellStrategy === 'SOURCE_PAIRS_V1')) return 'Source pairs: shifts toward the average entry price are unavailable. Cell restoration can be enabled separately.';
  return '';
}

// Clear incompatible draft controls, including stale saved or externally supplied values.
// Replenishment is independent of average shift and supported for paired consumers.
export function normalizeGridAutomationDraft(draft) {
  const selected = draft?.symbols?.filter(row => row?.enabled) || [];
  if (!selected.length || !selected.every(row => row.sellStrategy === 'SOURCE_PAIRS_V1')) return draft;
  if (draft.automationControls?.shift === false) return draft;
  return { ...draft, automationControls: { ...draft.automationControls, shift: false } };
}
