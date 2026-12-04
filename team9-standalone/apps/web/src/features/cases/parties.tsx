import {GUARANTEE_LABELS} from '@hsbc/contracts/mixed-guarantee';
import './parties.css';

export function guaranteeTypesLabel(types?: string[]) {
  return types?.map(type => GUARANTEE_LABELS[type] ?? type).join(' + ') || undefined;
}

/** Shared by the case list and the workbench so both show the same party names. */
export function CaseParties({names}: {names?: string[]}) {
  if (!names?.length) return <span className="muted">待确认</span>;
  if (names.length === 1) return <span>{names[0]}</span>;
  return <details className="case-list-parties"><summary>{names[0]} 等 {names.length} 个</summary><ol>{names.map((name, index) => <li key={index}>{name}</li>)}</ol></details>;
}
