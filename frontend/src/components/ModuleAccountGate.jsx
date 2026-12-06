import { AccountGate } from '../app/AccountContext';

export default function ModuleAccountGate({ children }) {
  return <AccountGate>{children}</AccountGate>;
}
