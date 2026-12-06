// Demo only: shared React binding of one per-workspace controller of original per-coin SETTING
// saves ( pattern, now shared by auto-margin and downside). `create(options)` is the feature's
// controller factory (createGridAutoMarginRequests / createGridDownsideRequests).
// The controller lives in a ref (stable identity); re-render is requested only while mounted (detach() on
// unmount, so no setState after unmount). Stored originals are restored and read read-only whenever this
// workspace shows a Demo account. Never resends. `refresh` must resolve to the fresh Grid state it loaded
// (null when it failed or was superseded); the controller claims "current" only from that returned state.
// The view context (trading mode + account, read from the latest render) is captured by the controller when a
// send/read starts and must be unchanged when the reply arrives and across the refresh.
import { useEffect, useRef, useState } from 'react';

export function useGridSettingRequests({ create, api, accountId, tradingMode, refresh, onNotice, storage, randomUUID } = {}) {
  const [, setVersion] = useState(0);
  const latestRef = useRef(null);
  latestRef.current = { api, accountId, tradingMode, refresh, onNotice };
  const controllerRef = useRef(null);
  if (!controllerRef.current) {
    controllerRef.current = create({
      getApi: () => latestRef.current.api,
      getAccountId: () => latestRef.current.accountId,
      getContext: () => `${latestRef.current.tradingMode ?? ''}\n${latestRef.current.accountId ?? ''}`,
      storage: storage ?? (() => globalThis.localStorage),
      randomUUID: randomUUID ?? (() => globalThis.crypto.randomUUID()),
      refresh: () => latestRef.current.refresh?.() ?? null,
      notice: (value) => latestRef.current.onNotice?.(value),
      onChange: () => setVersion((value) => value + 1),
    });
  }
  const controller = controllerRef.current;
  useEffect(() => {
    controller.attach();
    return () => controller.detach();
  }, [controller]);
  useEffect(() => {
    if (tradingMode === 'DEMO' && accountId) controller.restore(accountId);
  }, [controller, tradingMode, accountId]);
  return controller;
}
