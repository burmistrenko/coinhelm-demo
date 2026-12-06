export function marginModeLabel(mode) {
  if (mode === 'REGULAR_MARGIN') return 'Cross';
  if (mode === 'ISOLATED_MARGIN') return 'Isolated';
  if (mode === 'PORTFOLIO_MARGIN') return 'Portfolio';
  return 'Not defined';
}
