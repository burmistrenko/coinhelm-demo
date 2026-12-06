// Demo only: status of an unresolved original auto-margin SETTING save, shared by the
// protection window and the Lifebuoy dialog. Same pattern as the TP/SL recovery alert (MUI
// Alert with inherit-colour small action buttons). Text states the situation; colour is not the only cue.
// Actions are read-only lookup and explicit seal; nothing here resends the save.
// thin wrapper of the shared GridSettingRecovery (identical rendered Alert/buttons and labels).
import GridSettingRecovery from './GridSettingRecovery';

export default function GridAutoMarginRecovery({ recovery, onCheck, onSeal }) {
  // Called as a plain function (stateless, no hooks) so the rendered tree is the same Alert as before.
  return GridSettingRecovery({ recovery, onCheck, onSeal });
}
