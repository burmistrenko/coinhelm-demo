import { commandRequestStorage } from './gridCommandRequest.js';
import { readKeepRequest, saveKeepRequest, clearKeepRequest, keepRecoveryNotice } from './gridKeepRequest.js';
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const stop = commandRequestStorage('coinhelm.demo-stop-symbol-request.', op => op.kind === 'STOP'
  && /^[A-Z0-9]+$/.test(op.symbol) && uuid.test(op.cycleGeneration)
  && Number.isSafeInteger(op.policyRevision) && op.policyRevision >= 0
  && typeof op.successText === 'string'
  && (op.commandId == null || Number.isSafeInteger(op.commandId) && op.commandId > 0));
// Demo RESTART also keeps the original cycle number, so recovery can tell the
// expected successor cycle of this command from an unrelated run/cycle change.
const restartFields = op => op.kind === 'RESTART'
  && /^[A-Z0-9]+$/.test(op.symbol) && uuid.test(op.cycleGeneration)
  && Number.isSafeInteger(op.policyRevision) && op.policyRevision >= 0
  && Number.isSafeInteger(op.cycleNumber) && op.cycleNumber >= 0
  && typeof op.successText === 'string'
  && (op.startNotified == null || typeof op.startNotified === 'boolean')
  && (op.commandId == null || Number.isSafeInteger(op.commandId) && op.commandId > 0);
const restart = commandRequestStorage('coinhelm.demo-restart-symbol-request.', restartFields);
export const restartRequestValid = op => Boolean(op) && typeof op.accountId === 'string' && op.accountId !== ''
  && uuid.test(op.requestId) && uuid.test(op.runId) && restartFields(op);
// A RESTART record counts as saved only if it is valid and reads back as this exact request.
const saveRestart = (op, storage) => restartRequestValid(op) && restart.save(op, storage)
  && restart.read(op.accountId, storage)?.requestId === op.requestId;
export const readRestartRequest = restart.read;
export const readSymbolActionRequest = (accountId, storage) => readKeepRequest(accountId, storage) || stop.read(accountId, storage)
  || restart.read(accountId, storage);
export const saveSymbolActionRequest = (op, storage) => op.kind === 'STOP' ? stop.save(op, storage)
  : op.kind === 'RESTART' ? saveRestart(op, storage) : saveKeepRequest(op, storage);
export const clearSymbolActionRequest = (op, storage) => op.kind === 'STOP' ? stop.clear(op, storage)
  : op.kind === 'RESTART' ? restart.clear(op, storage) : clearKeepRequest(op, storage);
export const symbolActionRecoveryNotice = kind => kind === 'KEEP' ? keepRecoveryNotice
  : kind === 'RESTART' ? 'The restart response is not confirmed. Checking the original command; no repeat command is being sent.'
  : 'The STOP response is unconfirmed. Checking the original command; no duplicate command is sent.';
