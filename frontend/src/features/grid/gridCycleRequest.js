import { commandRequestStorage } from './gridCommandRequest.js';
const storage = commandRequestStorage('coinhelm.demo-cycle-request.', saved =>
  typeof saved.stopAfterCycle === 'boolean' && typeof saved.successText === 'string');
export const readCycleRequest = storage.read;
export const saveCycleRequest = storage.save;
export const clearCycleRequest = storage.clear;
