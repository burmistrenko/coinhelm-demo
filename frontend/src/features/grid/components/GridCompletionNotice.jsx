import { useState } from 'react';
import FloatingNotice from '../../../components/FloatingNotice';
import { completionNoticeKey, completionNoticeDismissed, dismissCompletionNotice } from '../gridCompletionNotice';

export default function GridCompletionNotice({ accountId, run, children }) {
  const key = completionNoticeKey(accountId, run);
  const [dismissed, setDismissed] = useState(null);
  if (!key || dismissed === key || completionNoticeDismissed(window.localStorage, key)) return null;
  return <FloatingNotice notice={{ severity: run.protection_trigger.reason === 'LIQUIDATION' ? 'error' : 'info', text: children }}
    onClose={() => { dismissCompletionNotice(window.localStorage, key); setDismissed(key); }} />;
}
