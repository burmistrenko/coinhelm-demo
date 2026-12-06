import { commandRequestStorage } from './gridCommandRequest.js';
const storage = commandRequestStorage('coinhelm.demo-stop-request.', saved => saved.action === 'STOP_ALL'
  && (saved.commandId == null || Number.isSafeInteger(saved.commandId) && saved.commandId > 0));
export const readStopRequest = storage.read;
export const saveStopRequest = storage.save;
export const clearStopRequest = storage.clear;
