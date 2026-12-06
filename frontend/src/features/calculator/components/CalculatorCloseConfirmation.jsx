import { useEffect, useRef, useState } from 'react';
import ConfirmationDialog from '../../../components/ConfirmationDialog';

export default function CalculatorCloseConfirmation({ api, position, details, onChanged, onCancel, onConfirm }) {
  const [snapshot, setSnapshot] = useState(position);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const active = useRef(true);
  const pending = useRef(false);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const refresh = async () => {
    if (pending.current) return;
    pending.current = true;
    setRefreshing(true); setError('');
    try {
      const fresh = await api.getCalculatorCloseQuote(position.symbol);
      if (!active.current) return;
      if (!fresh || fresh.orderId !== position.orderId || fresh.symbol !== position.symbol
        || fresh.direction !== position.direction || fresh.status !== 'ACTIVE') {
        throw new Error('The position has changed. Close the window and check the current position.');
      }
      setSnapshot(fresh); onChanged(fresh);
    } catch (failure) {
      if (active.current) setError(failure.status === 404
        ? 'The open position is no longer confirmed. Close the window and check the data.'
        : `Failed to update data: ${failure.message}`);
    } finally {
      pending.current = false;
      if (active.current) setRefreshing(false);
    }
  };
  return <ConfirmationDialog open title={`Close position · ${position.symbol}`}
    description={`The entire ${position.direction} position will be closed by a reduce-only Market order.`}
    details={[...details(snapshot), `Data as of ${new Date(Number(snapshot.observedAtMs)).toLocaleString('en-US')}.`]}
    confirmLabel="Close at market" confirmColor="error" actionError={error}
    confirmDisabled={Boolean(error)} refreshing={refreshing} onRefresh={refresh}
    onCancel={onCancel} onConfirm={() => { if (!pending.current && !error) onConfirm(snapshot.orderId); }} />;
}
