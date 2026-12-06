import { API_TRANSPORT_ERROR_CODE, API_UNAVAILABLE_MESSAGE } from '../api/client.js';

export const AUTH_VIEW = Object.freeze({
  BOOTING: 'BOOTING',
  ERROR: 'ERROR',
  APP: 'APP',
  LOGIN: 'LOGIN',
});

export const SERVICE_UNAVAILABLE_MESSAGE = (
  'The CoinHelm service is temporarily unavailable: data could not be retrieved. Please try again later.'
);

export function isDefinitiveAuthFailure(error) {
  return error?.status === 401 || error?.status === 403;
}

export function bootstrapErrorMessage(error) {
  if (error?.code === API_TRANSPORT_ERROR_CODE) return API_UNAVAILABLE_MESSAGE;
  if (error?.status >= 500 && typeof error.message === 'string' && error.message.trim()) {
    return error.message.trim();
  }
  return SERVICE_UNAVAILABLE_MESSAGE;
}

export function authViewState({ booting, user, bootstrapError }) {
  if (booting) return AUTH_VIEW.BOOTING;
  if (bootstrapError) return AUTH_VIEW.ERROR;
  return user ? AUTH_VIEW.APP : AUTH_VIEW.LOGIN;
}
