import { commandRequestStorage } from './gridCommandRequest.js';
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const storage = commandRequestStorage('coinhelm.demo-keep-request.', op => op.kind === 'KEEP'
  && /^[A-Z0-9]+$/.test(op.symbol) && uuid.test(op.cycleGeneration)
  && (op.policyRevision == null || Number.isSafeInteger(op.policyRevision) && op.policyRevision >= 0)
  && typeof op.successText === 'string'
  && (op.commandId == null || Number.isSafeInteger(op.commandId) && op.commandId > 0));
export const readKeepRequest = storage.read;
export const saveKeepRequest = storage.save;
export const clearKeepRequest = storage.clear;
export const keepRecoveryNotice = 'The KEEP response is unconfirmed. Checking the original command; no duplicate command is sent.';
