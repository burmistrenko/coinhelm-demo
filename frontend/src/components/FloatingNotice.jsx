import { useAccount } from '../app/AccountContext';
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useReducer } from 'react';
import { Alert, Box, Portal, Stack } from '@mui/material';
import { noticeContent, notificationQueue, visibleNotifications } from '../app/notificationQueue';

const NoticeContext = createContext(null);

export function NotificationProvider({ children }) {
  const [items, dispatch] = useReducer(notificationQueue, []);
  const publish = useCallback((id, notice) => dispatch({ id, notice }), []);
  const dismiss = useCallback((id) => dispatch({ id, notice: null }), []);
  const context = useMemo(() => ({ publish }), [publish]);
  return <NoticeContext.Provider value={context}>
    {children}
    <Portal>
      <Box sx={{ position: 'fixed', top: { xs: 132, lg: 76 }, left: 0, right: 0, px: 2,
        zIndex: theme => theme.zIndex.tooltip + 1, pointerEvents: 'none' }}>
        <Stack spacing={1} sx={{ width: '100%', maxWidth: 760, mx: 'auto', maxHeight: 'calc(100vh - 152px)', overflowY: 'auto' }}>
          {visibleNotifications(items).map(item => <Alert key={item.id} severity={item.severity || 'info'} variant="filled"
            closeText="Dismiss notification" role="status" aria-live="polite"
            onClose={() => { item.sources.forEach(source => { dismiss(source.id); source.onClose?.(); }); }}
            sx={{ pointerEvents: 'auto', boxShadow: 8, alignItems: 'center', overflowWrap: 'anywhere' }}>
            {item.text}{item.action}
          </Alert>)}
        </Stack>
      </Box>
    </Portal>
  </NoticeContext.Provider>;
}

export default function FloatingNotice({ notice, onClose, noticeKey }) {
  const { publish } = useContext(NoticeContext);
  const id = useId();
  const account = useAccount();
  const scope = noticeKey ?? account?.accountId;
  const latest = useRef();
  latest.current = { notice, onClose };
  const signature = notice ? `${scope ?? ''}:${notice.severity}:${noticeContent(notice.text)}:${noticeContent(notice.action)}` : null;
  useEffect(() => {
    publish(id, latest.current.notice ? {
      ...latest.current.notice, scope, onClose: () => latest.current.onClose?.(),
    } : null);
    // Deliberately retain delivered notices when their page unmounts.
  }, [id, publish, signature, scope]);
  return null;
}

export function EventNotice({ active = true, children, severity = 'info', onClose, action, noticeKey }) {
  return <FloatingNotice notice={active ? { severity, text: children, action } : null} onClose={onClose} noticeKey={noticeKey} />;
}
