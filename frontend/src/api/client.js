import { closedTradePeriodBounds } from '../features/reports/closedTradeFilters.js';
import { apiErrorMessage } from './errorMessage.js';

const TOKEN_KEY = 'coinhelm-access-token';
const AUTH_EXPIRED_EVENT = 'coinhelm-auth-expired';
export const API_UNAVAILABLE_MESSAGE = (
  'The CoinHelm service is temporarily unavailable. Check your connection and try again.'
);
export const API_TRANSPORT_ERROR_CODE = 'COINHELM_API_UNAVAILABLE';
let refreshPromise = null;
const pendingReads = new Map();
const readGenerations = new Map();

function token() {
  return window.localStorage.getItem(TOKEN_KEY) || '';
}

function clearToken() {
  window.localStorage.removeItem(TOKEN_KEY);
}

function notifyAuthExpired() {
  window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
}

export function isAuthRejection(errorOrStatus) {
  const status = typeof errorOrStatus === 'number' ? errorOrStatus : errorOrStatus?.status;
  return status === 401 || status === 403;
}

async function fetchApi(path, options) {
  try {
    return await fetch(path, options);
  } catch {
    const error = new Error(API_UNAVAILABLE_MESSAGE);
    error.code = API_TRANSPORT_ERROR_CODE;
    throw error;
  }
}

async function performRefresh(failedToken = '') {
  const currentToken = token();
  if (currentToken && currentToken !== failedToken) return currentToken;

  const response = await fetchApi('/api/auth/refresh', {
    method: 'POST',
    headers: { Accept: 'application/json' },
    credentials: 'same-origin',
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.accessToken) {
    const error = new Error(apiErrorMessage(
      data.detail,
      response.ok ? 'The authentication service returned an invalid response' : 'Session expired',
    ));
    error.status = response.status;
    if (isAuthRejection(error)) {
      if (!failedToken || token() === failedToken) clearToken();
      notifyAuthExpired();
    }
    throw error;
  }
  window.localStorage.setItem(TOKEN_KEY, data.accessToken);
  return data.accessToken;
}

async function refreshAccessToken(failedToken = '') {
  if (globalThis.navigator?.locks?.request) {
    return globalThis.navigator.locks.request('coinhelm-auth-refresh', () => performRefresh(failedToken));
  }
  if (!refreshPromise) {
    refreshPromise = performRefresh(failedToken).finally(() => { refreshPromise = null; });
  }
  return refreshPromise;
}

async function request(path, options = {}, retryAuth = true) {
  const sentToken = token();
  const headers = { Accept: 'application/json', ...(options.headers || {}) };
  if (options.body) headers['Content-Type'] = 'application/json';
  if (sentToken) headers.Authorization = `Bearer ${sentToken}`;
  const response = await fetchApi(path, { ...options, headers, credentials: 'same-origin' });
  const data = await response.json().catch(() => ({}));
  const refreshForbidden = ['/api/auth/login', '/api/auth/refresh', '/api/auth/logout'].includes(path);
  if (response.status === 401 && retryAuth && !refreshForbidden) {
    try {
      await refreshAccessToken(sentToken);
      return request(path, options, false);
    } catch (error) {
      // A definitive refresh rejection already cleared the local session and
      // notified the app. Transient service failures must remain recoverable.
      if (!isAuthRejection(error)) throw error;
    }
  }
  if (!response.ok) {
    const error = new Error(apiErrorMessage(data.detail, response.status >= 500
      ? 'CoinHelm server error. No detailed reason received. Refresh the data to check the status of the operation.'
      : 'Request failed'));
    error.status = response.status;
    if (error.message.startsWith('Reconnection required.')) {
      window.dispatchEvent(new Event('coinhelm-accounts-changed'));
    }
    const retryAfter = Number(response.headers.get('Retry-After'));
    if (Number.isFinite(retryAfter) && retryAfter > 0) error.retryAfterMs = retryAfter * 1000;
    throw error;
  }
  return data;
}

export function createAccountApi(accountId = '') {
  const scopedRequest = (path, options = {}, retryAuth = true) => {
    const execute = () => request(path, {
      ...options, headers: { ...options.headers, ...(accountId ? { 'X-Exchange-Account-Id': accountId } : {}) },
    }, retryAuth);
    if ((options.method || 'GET') !== 'GET') {
      const invalidateReads = () => readGenerations.set(accountId, (readGenerations.get(accountId) || 0) + 1);
      // Reads started before or during a command cannot confirm its result.
      invalidateReads();
      return execute().finally(invalidateReads);
    }
    // Share only overlapping identical reads. No stale response cache or write replay.
    const key = JSON.stringify([token(), accountId, path, options.headers || {}, retryAuth, readGenerations.get(accountId) || 0]);
    if (pendingReads.has(key)) return pendingReads.get(key);
    const pending = execute().finally(() => { if (pendingReads.get(key) === pending) pendingReads.delete(key); });
    pendingReads.set(key, pending);
    return pending;
  };
  return {
  retainedNativeTp: (action, payload) => scopedRequest(`/api/grid/neutral/native-tp/${action}`, { method: 'POST', body: JSON.stringify(payload) }),
  getNeutralGrid: () => scopedRequest('/api/grid/neutral'),
  getNeutralEconomics: runId => scopedRequest(`/api/grid/neutral/economics/${encodeURIComponent(runId)}`),
  quoteNeutralGridClose: runId => scopedRequest(`/api/grid/neutral/close-quote/${encodeURIComponent(runId)}`),
  neutralGrid: (action, payload) => scopedRequest(`/api/grid/neutral/${action}`, { method: 'POST', body: JSON.stringify(payload) }),
  getGridOperations: () => scopedRequest('/api/grid/operations'),
  hasToken: () => Boolean(token()),
  clearToken,
  authExpiredEvent: AUTH_EXPIRED_EVENT,
  restoreSession: () => refreshAccessToken(token()),
  login: async (email, password) => {
    const result = await scopedRequest('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
    window.localStorage.setItem(TOKEN_KEY, result.accessToken);
    return result;
  },
  logout: async () => {
    try {
      return await scopedRequest('/api/auth/logout', { method: 'POST' }, false);
    } finally {
      clearToken();
    }
  },
  ensureRefreshSession: () => scopedRequest('/api/auth/session', { method: 'POST' }),
  me: () => scopedRequest('/api/auth/me'),
  changePassword: async (payload) => {
    const result = await scopedRequest('/api/auth/change-password', {
      method: 'POST', body: JSON.stringify(payload),
    });
    if (result.accessToken) window.localStorage.setItem(TOKEN_KEY, result.accessToken);
    return result;
  },
  getPreferences: () => scopedRequest('/api/profile/preferences'),
  savePreferences: (payload) => scopedRequest('/api/profile/preferences', {
    method: 'PUT', body: JSON.stringify(payload),
  }),
  getExchangeAccounts: () => scopedRequest('/api/profile/exchange-accounts'),
  verifyExchangeAccount: (accountId) => scopedRequest(`/api/profile/exchange-accounts/${accountId}/verify`, { method: 'POST' }),
  getBinancePreflight: (accountId) => scopedRequest(`/api/profile/exchange-accounts/${accountId}/binance-preflight`),
  getBinanceMargin: (accountId, symbols = []) => scopedRequest(`/api/profile/exchange-accounts/${accountId}/binance-margin?${new URLSearchParams({ symbols: symbols.join(',') })}`),
  setBinanceMargin: (accountId, symbols) => scopedRequest(`/api/profile/exchange-accounts/${accountId}/binance-margin`, { method: 'PUT', body: JSON.stringify({ symbols, marginMode: 'ISOLATED_MARGIN' }) }),
  checkBinancePreflight: (accountId) => scopedRequest(`/api/profile/exchange-accounts/${accountId}/binance-preflight`, { method: 'POST' }),
  setExchangeAccountTheme: (accountId, theme) => scopedRequest(`/api/profile/exchange-accounts/${accountId}/theme`, {
    method: 'PUT', body: JSON.stringify({ theme }),
  }),
  createExchangeAccount: (payload) => scopedRequest('/api/profile/exchange-accounts', {
    method: 'POST', body: JSON.stringify(payload),
  }),
  updateExchangeAccount: (accountId, payload) => scopedRequest(`/api/profile/exchange-accounts/${accountId}`, {
    method: 'PUT', body: JSON.stringify(payload),
  }),
  setExchangeAccountLiveTrading: (accountId, enabled) => scopedRequest(`/api/profile/exchange-accounts/${accountId}/live-trading`, {
    method: 'PUT', body: JSON.stringify({ enabled }),
  }),
  getExchangeAccountCommand: (commandId) => scopedRequest(`/api/profile/exchange-accounts/commands/${commandId}`),
  selectModuleAccount: (module, accountId) => scopedRequest(`/api/profile/module-accounts/${module}`, {
    method: 'PUT', body: JSON.stringify({ accountId }),
  }),
  clearModuleAccount: (module) => scopedRequest(`/api/profile/module-accounts/${module}`, { method: 'DELETE' }),
  getDashboard: (accountId) => scopedRequest(`/api/dashboard?${new URLSearchParams({ accountId })}`),
  getDashboardSummary: (accountId) => scopedRequest(`/api/dashboard/summary?${new URLSearchParams({ accountId })}`),
  getDashboardPositions: (accountId) => scopedRequest(`/api/dashboard/positions?${new URLSearchParams({ accountId })}`),
  getDashboardOpenOrders: (accountId) => scopedRequest(`/api/dashboard/open-orders?${new URLSearchParams({ accountId })}`),
  getDashboardClosedTrades: (accountId, filters = {}) => {
    const now = new Date();
    const dayStartMs = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const params = { accountId, dayStartMs };
    if (filters.refreshExchange) params.refreshExchange = 'true';
    const { fromMs, toExclusiveMs } = closedTradePeriodBounds(filters, filters.period === 'TODAY' ? Date.now() : filters.nowMs ?? Date.now());
    if (filters.period === 'CUSTOM' && (fromMs == null || toExclusiveMs == null || toExclusiveMs <= fromMs)) return Promise.reject(new Error('Select valid dates for the period.'));
    if (fromMs != null) params.historyFromMs = fromMs;
    if (toExclusiveMs != null && fromMs != null) params.historyToMs = toExclusiveMs;
    return scopedRequest(`/api/dashboard/closed-trades?${new URLSearchParams(params)}`);
  },
  cancelDashboardOrder: (payload) => scopedRequest('/api/dashboard/orders/cancel', {
    method: 'POST', body: JSON.stringify(payload),
  }),
  getDashboardOrderCancellation: (commandId) => scopedRequest(`/api/dashboard/orders/cancel/${commandId}`),
  getMarketWorkspace: () => scopedRequest('/api/market/workspace'),
  getMarketQuote: (symbol) => scopedRequest(`/api/market/quote?${new URLSearchParams({ symbol })}`),
  saveMarketWorkspace: (settings) => scopedRequest('/api/market/workspace', { method: 'PUT', body: JSON.stringify(settings) }),
  addMarketSymbol: (symbol) => scopedRequest('/api/market/workspace/symbols', { method: 'POST', body: JSON.stringify({ symbol }) }),
  getMarketCandles: ({ symbol, interval, limit }) => {
    const query = new URLSearchParams({ symbol, interval, limit: String(limit) });
    return scopedRequest(`/api/market/candles?${query}`);
  },
  startGridOpportunities: (payload) => scopedRequest('/api/market/grid-opportunities', { method: 'POST', body: JSON.stringify(payload) }),
  getGridOpportunities: (id) => scopedRequest(`/api/market/grid-opportunities/${id}`),
  getGridOpportunityHistory: () => scopedRequest('/api/market/grid-opportunities'),
  getPriceChanges: (symbol, period) => scopedRequest(`/api/market/price-changes?${new URLSearchParams({ symbol, period })}`),
  getMarketAnalysisHistory: (limit = 50) => scopedRequest(`/api/market/analysis/history?limit=${limit}`),
  getMarketAnalysisStatus: () => scopedRequest('/api/market/analysis/status'),
  runMarketNewsAnalysis: (symbols) => scopedRequest('/api/market/analysis/news', {
    method: 'POST', body: JSON.stringify({ symbols }),
    headers: { 'Accept-Language': (['en', 'uk'].includes(globalThis.document?.documentElement?.lang) ? document.documentElement.lang : 'en') },
  }),
  runMarketVolatilityAnalysis: (period, settings = {}) => scopedRequest('/api/market/analysis/volatility', {
    method: 'POST', body: JSON.stringify({ period, ...settings }),
  }),
  getCalculatorActiveOrders: () => scopedRequest('/api/calculator/active-orders'),
  getCalculatorHistory: (accountId) => scopedRequest(`/api/calculator/history?${new URLSearchParams({ accountId })}`),
  getCalculatorSnapshot: (symbol) => scopedRequest(`/api/calculator/snapshot?${new URLSearchParams({ symbol })}`),
  getExchangeFees: (symbol) => scopedRequest(`/api/exchange-fees?${new URLSearchParams({ symbol })}`),
  getCalculatorContext: (symbol) => scopedRequest(`/api/calculator/context?${new URLSearchParams({ symbol })}`),
  calculateTrade: (payload) => scopedRequest('/api/calculator/quote', {
    method: 'POST', body: JSON.stringify(payload),
  }),
  placeCalculatedTrade: (requestId, inputs) => scopedRequest('/api/calculator/orders', {
    method: 'POST', body: JSON.stringify({ requestId, inputs }),
  }),
  getCalculatorCloseQuote: (symbol) => scopedRequest(`/api/calculator/positions/${encodeURIComponent(symbol)}/close-quote`),
  getCalculatorMargin: (orderId) => scopedRequest(`/api/calculator/positions/${encodeURIComponent(orderId)}/margin`),
  addCalculatorMargin: (payload) => scopedRequest('/api/calculator/positions/margin', { method: 'POST', body: JSON.stringify(payload) }),
  updateCalculatorProtection: (payload) => scopedRequest('/api/calculator/positions/protection', {
    method: 'POST', body: JSON.stringify(payload),
  }),
  closeCalculatorPosition: (orderId) => scopedRequest('/api/calculator/positions/close', {
    method: 'POST', body: JSON.stringify({ orderId }),
  }),
  getCalculatorCommand: (commandId) => scopedRequest(`/api/calculator/commands/${commandId}`),
  getMultiGrid: (accountId) => scopedRequest(`/api/grid/multi?${new URLSearchParams({ accountId })}`),
  getMultiGridState: (includeMarginAdditions = true) => scopedRequest(includeMarginAdditions ? '/api/grid/multi/state' : '/api/grid/multi/state?includeMarginAdditions=false'),
  calculateGridMarketStudy: (payload) => scopedRequest('/api/grid/multi/market-studies/calculate', { method: 'POST', body: JSON.stringify(payload) }),
  getGridMarketStudies: (page = 1) => scopedRequest(`/api/grid/multi/market-studies?page=${page}`),
  getGridMarketStudy: (id) => scopedRequest(`/api/grid/multi/market-studies/${encodeURIComponent(id)}`),
  saveGridMarketStudy: (id) => scopedRequest(`/api/grid/multi/market-studies/${encodeURIComponent(id)}/save`, { method: 'POST' }),
  getMultiGridHistory: (accountId, includeCompleted = true) => scopedRequest(`/api/grid/multi/history?${new URLSearchParams({ accountId, includeCompleted })}`),
  getMultiGridEconomics: (accountId) => scopedRequest(`/api/grid/multi/economics?${new URLSearchParams({ accountId })}`),
  getMultiGridCycleReport: (accountId, runId, symbol, cycleNumber) => scopedRequest(`/api/grid/multi/history/${encodeURIComponent(runId)}/${encodeURIComponent(symbol)}/${encodeURIComponent(cycleNumber)}?${new URLSearchParams({ accountId })}`),
  calculateMultiGrid: (config) => scopedRequest('/api/grid/multi/calculate', {
    method: 'POST', body: JSON.stringify({ config }),
  }),
  saveMultiGrid: (config) => scopedRequest('/api/grid/multi/save', {
    method: 'POST', body: JSON.stringify({ config }),
  }),
  startMultiGrid: (config) => scopedRequest('/api/grid/multi/start', {
    method: 'POST', body: JSON.stringify({ config }),
  }),
  stopMultiGrid: (identity) => scopedRequest('/api/grid/multi/stop', { method: 'POST', ...(identity ? { body: JSON.stringify(identity) } : {}) }),
  getMultiGridStopRequest: (requestId) => scopedRequest(`/api/grid/multi/stop/requests/${encodeURIComponent(requestId)}`),
  getMultiGridStopSymbolRequest: requestId => scopedRequest(`/api/grid/multi/stop-symbol/requests/${encodeURIComponent(requestId)}`),
  stopMultiGridSymbol: (symbol, identity) => scopedRequest('/api/grid/multi/stop-symbol', {
    method: 'POST', body: JSON.stringify({ symbol, ...identity }),
  }),
  getMultiGridKeepRequest: (requestId) => scopedRequest(`/api/grid/multi/keep/requests/${encodeURIComponent(requestId)}`),
  keepMultiGridPosition: (symbol, identity) => scopedRequest('/api/grid/multi/keep-position-symbol', {
    method: 'POST', body: JSON.stringify({ symbol, ...identity }),
  }),
  closeMultiGridPosition: (symbol) => scopedRequest('/api/grid/multi/close-position-symbol', {
    method: 'POST', body: JSON.stringify({ symbol }),
  }),
  // Live/legacy callers pass no identity: body stays exactly { symbol }.
  restartMultiGridSymbol: (symbol, identity) => scopedRequest('/api/grid/multi/restart-symbol', {
    method: 'POST', body: JSON.stringify({ symbol, ...identity }),
  }),
  getMultiGridRestartRequest: requestId => scopedRequest(`/api/grid/multi/restart-symbol/requests/${encodeURIComponent(requestId)}`),
  setMultiGridCyclePolicy: (symbol, stopAfterCycle, identity = {}) => scopedRequest('/api/grid/multi/cycle-policy', {
    method: 'PUT', body: JSON.stringify({ symbol: symbol || null, stopAfterCycle, ...identity }),
  }),
  getMultiGridCycleRequest: (requestId) => scopedRequest(`/api/grid/multi/cycle-policy/requests/${encodeURIComponent(requestId)}`),
  setGridBuyStreakPolicy: (payload) => scopedRequest('/api/grid/multi/buy-streak-policy', { method: 'PUT', body: JSON.stringify(payload) }),
  // Demo: read-only lookup of the original BUY-streak setting save (never sends a save).
  getGridBuyStreakPolicyRequest: (requestId) => scopedRequest(`/api/grid/multi/buy-streak-policy/requests/${encodeURIComponent(requestId)}`),
  // Demo: explicit user cancel of an unconfirmed original; returns the original if it exists.
  sealGridBuyStreakPolicyRequest: (requestId, body) => scopedRequest(`/api/grid/multi/buy-streak-policy/requests/${encodeURIComponent(requestId)}/seal`, {
    method: 'POST', body: JSON.stringify(body),
  }),
  setGridAutomationControls: (payload) => scopedRequest('/api/grid/multi/automation-controls', { method: 'PUT', body: JSON.stringify(payload) }),
  // Demo: read-only lookup of the original automation setting save (never sends a save).
  getGridAutomationRequest: (requestId) => scopedRequest(`/api/grid/multi/automation-controls/requests/${encodeURIComponent(requestId)}`),
  // Demo: explicit user cancel of an unconfirmed original; returns the original if it exists.
  sealGridAutomationRequest: (requestId, body) => scopedRequest(`/api/grid/multi/automation-controls/requests/${encodeURIComponent(requestId)}/seal`, {
    method: 'POST', body: JSON.stringify(body),
  }),
  // `identity` ({ requestId, runId }) is supplied only by the Demo flow; without it the body is
  // exactly the legacy { symbol, enabled, cycleGeneration, policyRevision }.
  setMultiGridAutoMarginPolicy: (symbol, enabled, cycleGeneration, policyRevision, identity) => scopedRequest('/api/grid/multi/auto-margin-policy', {
    method: 'PUT', body: JSON.stringify({ symbol, enabled, cycleGeneration, policyRevision,
      ...(identity ? { requestId: identity.requestId, runId: identity.runId } : {}) }),
  }),
  // Demo: read-only lookup of the original setting save (never sends a save).
  getMultiGridAutoMarginPolicyRequest: (requestId) => scopedRequest(`/api/grid/multi/auto-margin-policy/requests/${encodeURIComponent(requestId)}`),
  // Demo: explicit user cancel of an unconfirmed original; returns the original if it exists.
  sealMultiGridAutoMarginPolicyRequest: (requestId, body) => scopedRequest(`/api/grid/multi/auto-margin-policy/requests/${encodeURIComponent(requestId)}/seal`, {
    method: 'POST', body: JSON.stringify(body),
  }),
  // `identity` ({ requestId, runId }) is supplied only by the Demo flow, which then passes
  // profitBufferPct as the exact canonical decimal TEXT; without it the body is exactly the legacy
  // { symbol, enabled, profitBufferPct, cycleGeneration, policyRevision } (Live: numeric buffer, unchanged).
  setMultiGridDownsidePolicy: (symbol, enabled, profitBufferPct, cycleGeneration, policyRevision, identity) => scopedRequest('/api/grid/multi/downside-policy', {
    method: 'PUT', body: JSON.stringify({ symbol, enabled, profitBufferPct, cycleGeneration, policyRevision,
      ...(identity ? { requestId: identity.requestId, runId: identity.runId } : {}) }),
  }),
  // Demo: read-only lookup of the original downside setting save (never sends a save).
  getMultiGridDownsidePolicyRequest: (requestId) => scopedRequest(`/api/grid/multi/downside-policy/requests/${encodeURIComponent(requestId)}`),
  // Demo: explicit user cancel of an unconfirmed original; returns the original if it exists.
  sealMultiGridDownsidePolicyRequest: (requestId, body) => scopedRequest(`/api/grid/multi/downside-policy/requests/${encodeURIComponent(requestId)}/seal`, {
    method: 'POST', body: JSON.stringify(body),
  }),
  setMultiGridBuyPolicy: (symbol, buyPaused, cycleGeneration, policyRevision) => scopedRequest('/api/grid/multi/buy-policy', {
    method: 'PUT', body: JSON.stringify({ symbol, buyPaused, cycleGeneration, policyRevision }),
  }),
  getMultiGridBuyRequest: (operation) => {
    const query = new URLSearchParams(Object.fromEntries(['runId', 'symbol', 'buyPaused', 'cycleGeneration', 'policyRevision', 'commandId']
      .filter(key => operation[key] != null).map(key => [key, String(operation[key])])));
    return scopedRequest(`/api/grid/multi/buy-policy/request?${query}`);
  },
  getGridAdditionAvailability: () => scopedRequest('/api/grid/multi/additions/availability'),
  calculateGridAdditions: (config) => scopedRequest('/api/grid/multi/calculate-additions', {method:'POST',body:JSON.stringify({config})}),
  addGridSymbols: (config) => scopedRequest('/api/grid/multi/add-symbols', {method:'POST',body:JSON.stringify({config})}),
  calculateMultiGridSymbol: (symbol, investmentUsdt) => scopedRequest('/api/grid/multi/calculate-symbol', {
    method: 'POST', body: JSON.stringify({ symbol, investmentUsdt }),
  }),
  addMultiGridSymbol: (symbol, investmentUsdt) => scopedRequest('/api/grid/multi/add-symbol', {
    method: 'POST', body: JSON.stringify({ symbol, investmentUsdt }),
  }),
  quoteGridPositionControl: (payload) => scopedRequest('/api/grid/multi/position-control-quote', {
    method: 'POST', body: JSON.stringify(payload),
  }),
  quoteGridExtraBuy: (payload) => scopedRequest('/api/grid/multi/extra-buy/quote', { method: 'POST', body: JSON.stringify(payload) }),
  quoteGridLifebuoy: (payload) => scopedRequest('/api/grid/multi/lifebuoy/quote', { method: 'POST', body: JSON.stringify(payload) }),
  getGridLifebuoyHistory: (accountId) => scopedRequest(`/api/grid/multi/lifebuoy-history?accountId=${encodeURIComponent(accountId)}`),
  applyGridLifebuoy: (sessionId) => scopedRequest('/api/grid/multi/lifebuoy/apply', { method: 'POST', body: JSON.stringify({ sessionId }) }),
  gridOrderCancel: (action, payload) => scopedRequest(`/api/grid/multi/order-cancel/${action}`, { method: 'POST', body: JSON.stringify(payload) }),
  partialClose: (action, payload) => scopedRequest(`/api/positions/partial-close/${action}`, { method: 'POST', body: JSON.stringify(payload) }),
  gridRestore: (action, payload) => scopedRequest(`/api/grid/multi/restore/${action}`, { method: 'POST', body: JSON.stringify(payload) }),
  gridOrderPrice: (action, payload) => scopedRequest(`/api/grid/multi/order-price/${action}`, { method: 'POST', body: JSON.stringify(payload) }),
  gridMarginReturn: (action, payload) => scopedRequest(`/api/grid/${payload.neutralRunId ? 'neutral' : 'multi'}/margin-return/${action}`, { method: 'POST', body: JSON.stringify(payload) }),
  cancelGridLifebuoy: (sessionId) => scopedRequest('/api/grid/multi/lifebuoy/cancel', { method: 'POST', body: JSON.stringify({ sessionId }) }),
  stopGridLifebuoy: (sessionId) => scopedRequest('/api/grid/multi/lifebuoy/stop', { method: 'POST', body: JSON.stringify({ sessionId }) }),
  getGridLifebuoy: (sessionId) => scopedRequest(`/api/grid/multi/lifebuoy/${sessionId}`),
  applyGridExtraBuy: (batchId) => scopedRequest('/api/grid/multi/extra-buy/apply', { method: 'POST', body: JSON.stringify({ batchId }) }),
  getGridExtraBuy: (batchId) => scopedRequest(`/api/grid/multi/extra-buy/${batchId}`),
  quoteGridClose: (symbol) => scopedRequest('/api/grid/multi/position-control-quote', {
    method: 'POST', body: JSON.stringify({ symbol, action: 'CLOSE' }),
  }),
  // `identity` is supplied only by the Demo ordinary LONG margin flow; without it the body is the legacy one.
  addGridMargin: (payload, identity) => scopedRequest('/api/grid/multi/add-position-margin', {
    method: 'POST', body: JSON.stringify({ ...payload, ...(identity || {}), action: 'MARGIN' }),
  }),
  // Demo: read-only lookup of the original margin top-up (never sends a transfer).
  getGridMarginRequest: (requestId) => scopedRequest(`/api/grid/multi/margin/requests/${encodeURIComponent(requestId)}`),
  // Demo: explicit user cancel of an unconfirmed original; returns the original if it exists.
  sealGridMarginRequest: (requestId, payload, identity) => scopedRequest(`/api/grid/multi/margin/requests/${encodeURIComponent(requestId)}/seal`, {
    method: 'POST', body: JSON.stringify({ ...payload, ...identity, action: 'MARGIN' }),
  }),
  // `identity` is supplied only by the Demo TP/SL flow; without it the body is the legacy one.
  updateGridProtection: (payload, identity) => scopedRequest('/api/grid/multi/update-position-protection', {
    method: 'POST', body: JSON.stringify({ ...payload, ...(identity || {}), action: 'PROTECTION' }),
  }),
  // Demo: read-only lookup of the original TP/SL request (never sends a change).
  getGridProtectionRequest: (requestId) => scopedRequest(`/api/grid/multi/protection/requests/${encodeURIComponent(requestId)}`),
  // Demo: explicit user cancel of an unconfirmed original; returns the original if it exists.
  sealGridProtectionRequest: (requestId, payload, identity) => scopedRequest(`/api/grid/multi/protection/requests/${encodeURIComponent(requestId)}/seal`, {
    method: 'POST', body: JSON.stringify({ ...payload, ...identity, action: 'PROTECTION' }),
  }),
  getMultiGridCommand: (commandId) => scopedRequest(`/api/grid/multi/commands/${commandId}`),
  getOpenAiConnection: () => scopedRequest('/api/profile/connections/openai'),
  saveOpenAiConnection: (payload) => scopedRequest('/api/profile/connections/openai', {
    method: 'PUT', body: JSON.stringify(payload),
  }),
  getUsers: ({ search = '', page = 1, pageSize = 25 } = {}) => {
    const query = new URLSearchParams({ search, page: String(page), pageSize: String(pageSize) });
    return scopedRequest(`/api/admin/users?${query}`);
  },
  createUser: (payload) => scopedRequest('/api/admin/users', {
    method: 'POST', body: JSON.stringify(payload),
  }),
};

}

export const api = createAccountApi();
