import { EventNotice } from '../../../components/FloatingNotice';
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { Stack, Typography } from '@mui/material';
import { gridProtectionConfirmation } from '../gridProtectionConfirmation';
import { api, createAccountApi } from '../../../api/client';
import { useAccount } from '../../../app/AccountContext';
import { gridOperationsBlocked, gridOperationsForAccount, gridOperationNoticeMessage } from '../gridOperations';

const Context = createContext(null);
export const useGridOperations = () => useContext(Context);

export default function GridOperationsProvider({ children }) {
  const [items, setItems] = useState([]);
  const [pending, setPending] = useState([]);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState('');
  const [protectionEdits, setProtectionEdits] = useState([]);
  const protectionRef = useRef([]); protectionRef.current = protectionEdits;
  const queue = useRef(Promise.resolve());
  const alive = useRef(true);
  // Poll fast only while an operation is in flight; otherwise slowly, and not at all in a hidden tab.
  const busy = useRef(false); busy.current = items.length > 0 || pending.length > 0;
  const refresh = useCallback(() => {
    // Serialize status reads: the read after submit must start after submit,
    // rather than reusing a pre-submit response that could briefly unlock UI.
    const next = queue.current.then(async () => {
      try {
        const result = await api.getGridOperations();
        if (alive.current) { setItems(result.items || []); setError(''); setReady(true); }
      } catch (failure) {
        if (alive.current) setError(failure.message);
      }
    });
    queue.current = next;
    return next;
  }, []);
  useEffect(() => {
    alive.current = true;
    let timer;
    const poll = async () => {
      if (document.visibilityState !== 'hidden') await refresh();
      if (alive.current) timer = window.setTimeout(poll, busy.current ? 2000 : 10000);
    };
    poll();
    const visible = () => { if (document.visibilityState === 'visible') refresh(); };
    document.addEventListener('visibilitychange', visible);
    return () => { alive.current = false; window.clearTimeout(timer); document.removeEventListener('visibilitychange', visible); };
  }, [refresh]);
  const withMarginPending = async (accountId, symbol, submit) => {
    const id = Symbol();
    setPending((old) => [...old, { id, accountId, symbol, message: 'Margin is being added. Grid controls are temporarily locked.' }]);
    try { return await submit(); }
    finally {
      await refresh();
      setPending((old) => old.filter((item) => item.id !== id));
    }
  };
  const updateProtection = useCallback((id, patch) => setProtectionEdits(old => old.map(edit => edit.id === id ? {...edit,...patch} : edit)), []);
  const beginProtection = useCallback(edit => {
    const id = window.crypto.randomUUID();
    setProtectionEdits(old => [...old, {...edit,id,phase:'SENDING',severity:'info',visible:true,text:`${edit.symbol}: saving TP/SL changes…`}]);
    return id;
  }, []);
  const acceptProtection = useCallback((id, targetRevision) => updateProtection(id, Number.isInteger(targetRevision)
    ? {targetRevision,phase:'VERIFYING',severity:'info',visible:true,text:'Changes saved. Reconciling TP/SL with the exchange…'}
    : {phase:'UNKNOWN',severity:'warning',visible:true,text:'Failed to confirm the saved protection version. Check current TP/SL.'}), [updateProtection]);
  const failProtection = useCallback((id, message) => updateProtection(id, {phase:'UNKNOWN',severity:'warning',visible:true,text:`Could not confirm that TP/SL was saved: ${message}. Check the current protection settings.`}), [updateProtection]);
  const dismissProtection = useCallback(id => updateProtection(id,{visible:false}), [updateProtection]);
  useEffect(() => {
    let active=true,timer;
    const poll=async()=>{
      const edits=protectionRef.current.filter(edit=>edit.phase==='VERIFYING');
      await Promise.allSettled([...new Set(edits.map(edit=>edit.accountId))].map(async accountId=>{
        try {
          const data=await createAccountApi(accountId).getNeutralGrid();
          if(!active)return;
          for(const edit of edits.filter(edit=>edit.accountId===accountId)) {
            const item=(data.runs || (data.run ? [{run:data.run,orders:data.orders}] : [])).find(item=>String(item.run.id)===String(edit.runId));
            const result=gridProtectionConfirmation(edit,item,{accountId,lastProtectionStop:data.lastProtectionStop});
            setProtectionEdits(old=>old.map(current=>current.id===edit.id && current.phase==='VERIFYING'
              ? {...current,...result,visible:current.phase!==result.phase || current.severity!==result.severity ? true : current.visible} : current));
          }
        } catch(failure) {
          if(active)for(const edit of edits.filter(edit=>edit.accountId===accountId)) updateProtection(edit.id,{severity:'warning',text:`${edit.symbol}: the change has been saved, but reconciliation with the exchange is temporarily unavailable: ${failure.message}. The check is ongoing.`});
        }
      }));
      if(active)timer=window.setTimeout(poll,2000);
    };
    void poll();return()=>{active=false;window.clearTimeout(timer);};
  },[updateProtection]);
  const blocked = (accountId) => gridOperationsBlocked({ items, pending, ready, error }, accountId);
  return <Context.Provider value={{ items, pending, ready, error, blocked, refresh, withMarginPending, protectionEdits, beginProtection, acceptProtection, failProtection, dismissProtection }}>{children}</Context.Provider>;
}

export function GridOperationsNotice() {
  const state = useGridOperations();
  const { account, accountId } = useAccount();
  const messages = gridOperationsForAccount(state, accountId);
  const active = Boolean(account && (messages.length || !state.ready || state.error));
  return <>{state.protectionEdits.map(edit=><EventNotice key={edit.id} active={edit.visible} noticeKey={`protection:${edit.accountId}:${edit.id}`} severity={edit.severity} onClose={()=>state.dismissProtection(edit.id)}>{edit.text}</EventNotice>)}<EventNotice active={active} severity={state.error || messages.some((item) => item.uncertain) ? 'warning' : 'info'}>
      <Typography fontWeight={800}>Grid management is temporarily limited · {account?.title}</Typography>
      <Stack spacing={.5}>
        {messages.map((item, index) => <Typography variant="body2" key={`${item.accountId}-${item.symbol}-${index}`}>
          {item.symbol}: {gridOperationNoticeMessage(item.message)}
        </Typography>)}
        {state.error ? <Typography variant="body2">Failed to verify completion of operation: {state.error}. Waiting for the connection to recover; controls remain locked.</Typography> : !state.ready ? <Typography variant="body2">Checking for an unfinished margin top-up or protective close…</Typography> : null}
      </Stack>
  </EventNotice></>;
}
