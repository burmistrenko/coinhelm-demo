export function calculatorReplacementState(orderId, submission) {
  if(!submission||String(submission.requestId)!==String(orderId))return 'BLOCKED';
  if(submission.status==='ENTRY_CANCELLED')return 'CANCELLED';
  if(['ACTIVE','CLOSING_MANUAL'].includes(submission.status))return 'FILLED';
  if(['ENTRY_OPEN','SUBMITTING','SUBMITTED'].includes(submission.status))return 'WAITING';
  return 'BLOCKED';
}
export function calculatorEntryPlan(inputs) {
  const keys=['symbol','direction','orderKind','entryPrice','takeProfitPct','stopLossPct','marginUsdt','leverage','fundingHours','demoMakerFeePct','demoTakerFeePct'];
  return Object.fromEntries(keys.filter(key=>Object.hasOwn(inputs||{},key)).map(key=>[key,inputs[key]==null?'':String(inputs[key])]));
}
