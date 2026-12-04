import { ModelExecutionError } from '../../model/gateway.js';

/** Private inbound names only; this does not authorize outbound source text. */
export function isSourceWitnessOutputKind(kind: string) {
  return kind === 'person' || kind === 'organization' || kind === 'address';
}

export function isLetterOutputEntity(value: { kind: string; original: string }) {
  return isSourceWitnessOutputKind(value.kind) &&
    /^[\p{L}\p{M}]+$/u.test(value.original.normalize('NFKC').toLocaleLowerCase('en-US'));
}

const graphemes = new Intl.Segmenter('und', { granularity: 'grapheme' });
/**
 * Generic names of identifier fields, as the assistant writes them when it asks for or
 * explains a missing number. Each names a kind of number, never a number, yet NER can tag
 * the bare label as an identity number. Program-owned and letters only; never extend this
 * from configuration, user text or source text.
 */
export const IDENTIFIER_LABELS = Object.freeze([
  '客户号', '客户编号', '客户号码', '客戶號', '客戶編號', '客戶號碼',
  '授信函号码', '授信函编号', '授信函號碼', '授信函編號',
  '商业登记号码', '商业登记证号码', '商業登記號碼', '商業登記證號碼', '登记号码', '登記號碼',
  '公司编号', '公司編號', '公司注册编号', '公司註冊編號', '注册编号', '註冊編號',
  '身份证号码', '身份證號碼', '证件号码', '證件號碼', '护照号码', '護照號碼',
] as const);
// Application-owned UI labels only, never configurable/user text or values.
// Identifier kinds admit only the complete literal label, never its substrings.
const publicLabels = [
  { text: '境外贷款', kinds: ['organization', 'address'], exact: false },
  { text: 'overseas_loan', kinds: ['organization', 'address'], exact: false },
  { text: '司法管辖地', kinds: ['address'], exact: false },
  { text: '公司担保', kinds: ['organization'], exact: false },
  { text: '公司担保类型', kinds: ['organization'], exact: false },
  ...IDENTIFIER_LABELS.map(text => ({ text, kinds: ['identity'], exact: true })),
  // Generic jurisdiction nouns the assistant uses when governing-law places are
  // masked; NER tags them as locations though they name no place. Only a span
  // wholly inside one is admitted: "上海地区" still needs a source witness.
  ...['管辖地区', '司法管辖区', '适用地区', '地区名称', '管辖地', '地区', '地名', '国家', '法域']
    .map(text => ({ text, kinds: ['address'], exact: false })),
];
const MAX_OUTPUT_SOURCE_MATCHES = 100_000;
// What may sit between an identifier label and its value: spaces, a colon, number sign,
// equals sign, hyphen or underscore (compared after NFKC, so full-width forms count too).
const valueJoiners = /[\p{White_Space}:#=_-]/u;
// Chinese prose around a label is Han; any digit, or a letter or mark of another script, may be a value.
const valueCharacter = (character = '') => /^\p{N}$/u.test(character) || /^[\p{L}\p{M}]$/u.test(character) && !/^\p{Script=Han}$/u.test(character);
/** A value character next to the label, at most joined by those marks: "客户编号AB12",
 * "授信函号码：123". A mask stand-in (U+FFFC) is not a literal value: its alias rules apply. */
function valueAttached(text: string, start: number, end: number) {
  const before = [...text.slice(Math.max(0, start - 16), start).normalize('NFKC')];
  while (before.length && valueJoiners.test(before.at(-1)!)) before.pop();
  const after = [...text.slice(end, end + 16).normalize('NFKC')];
  while (after.length && valueJoiners.test(after[0]!)) after.shift();
  return valueCharacter(before.at(-1)) || valueCharacter(after[0]);
}

export type OutputEntityRejectionShape = {
  literalFound: boolean; partialGrapheme: boolean; opaqueBoundary: boolean;
  publicSpan: 'none' | 'partial' | 'complete';
};
type OutputEntityOccurrenceResult = { accepted: true } | { accepted: false; rejection: OutputEntityRejectionShape };
/** Same bounded decision, with shape-only evidence from its single lookup. */
export function inspectOutputEntityOccurrences(text: string) {
  const boundaries = new Set<number>([0]);
  for (const part of graphemes.segment(text)) boundaries.add(part.index + part.segment.length);
  let matches = 0;
  const find = (needle: string) => {
    if (!needle || needle.length > 2000 || [...needle].some(character => character.length === 1 && /[\uD800-\uDFFF]/u.test(character))) return [];
    const found: Array<{ start: number; end: number; complete: boolean }> = [];
    let at = 0;
    while ((at = text.indexOf(needle, at)) !== -1) {
      if (++matches > MAX_OUTPUT_SOURCE_MATCHES) throw new ModelExecutionError('input_budget_exhausted');
      const end = at + needle.length;
      found.push({ start: at, end, complete: boundaries.has(at) && boundaries.has(end) });
      at++;
    }
    return found;
  };
  const labelSpans = publicLabels.flatMap(label => find(label.text).filter(span => span.complete)
    .map(span => ({ ...span, label })));
  // A value attached to an identifier label, or to a longer label overlapping it ("客户号"
  // inside "客户号码AB12"), withdraws that occurrence: there the label may carry the number.
  const attached = labelSpans.filter(span => span.label.exact && valueAttached(text, span.start, span.end));
  const publicSpans = labelSpans.filter(span => !span.label.exact ||
    !attached.some(other => other.start < span.end && span.start < other.end));
  return (entity: { kind: string; text: string }, sourceWitness: boolean): OutputEntityOccurrenceResult => {
    if (!isSourceWitnessOutputKind(entity.kind) &&
      !publicLabels.some(label => label.exact && label.text === entity.text && label.kinds.includes(entity.kind))) return { accepted: false, rejection: {
      literalFound: false, partialGrapheme: false, opaqueBoundary: entity.text.includes('\uFFFC'), publicSpan: 'none',
    } }; // Unsupported kinds never inspect/consume occurrences, as before.
    const occurrences = find(entity.text);
    // Public labels never establish a person's identity. A detected person
    // always needs the same exact, currently cited alias witness as other names.
    const covered = (span: { start: number; end: number; complete: boolean }) =>
      span.complete && publicSpans.some(publicSpan => publicSpan.label.kinds.includes(entity.kind) &&
        (!publicSpan.label.exact || publicSpan.label.text === entity.text) &&
        publicSpan.start <= span.start && publicSpan.end >= span.end);
    const accepted = occurrences.length > 0 && occurrences.every(span => span.complete &&
      (isSourceWitnessOutputKind(entity.kind) && sourceWitness || covered(span)));
    if (accepted) return { accepted: true };
    const publicCount = occurrences.filter(covered).length;
    return { accepted: false, rejection: { literalFound: occurrences.length > 0,
      partialGrapheme: occurrences.some(span => !span.complete), opaqueBoundary: entity.text.includes('\uFFFC'),
      publicSpan: publicCount === 0 ? 'none' : publicCount === occurrences.length ? 'complete' : 'partial' } };
  };
}

/** Exact literal occurrences only; preserves the original boolean interface. */
export function outputEntityOccurrences(text: string) {
  const inspect = inspectOutputEntityOccurrences(text);
  return (entity: { kind: string; text: string }, sourceWitness: boolean) => inspect(entity, sourceWitness).accepted;
}
