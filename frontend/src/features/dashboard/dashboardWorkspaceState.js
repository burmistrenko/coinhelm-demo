// Retained only for this signed-in browser session, separately per account.
const workspaces = new Map();
export const defaultDashboardFilters = {
  closedPeriod: 'TODAY', closedSymbol: 'ALL', closedDateFrom: '', closedDateTo: '',
  openOrderSymbol: 'ALL', openOrderIntent: 'ALL', openOrderStatus: 'ALL', openOrderDistanceSort: '',
};
export function readDashboardWorkspace(accountId) {
  const saved = workspaces.get(accountId);
  return {
    filters: { ...defaultDashboardFilters, ...saved?.filters },
    sections: saved?.sections && Object.fromEntries(Object.entries(saved.sections).map(([name, section]) => [name, { ...section, loading: !section.data }])),
  };
}
export function saveDashboardWorkspace(accountId, sections, filters) {
  workspaces.set(accountId, { sections, filters: { ...filters } });
}
export function clearDashboardWorkspaces() { workspaces.clear(); }
