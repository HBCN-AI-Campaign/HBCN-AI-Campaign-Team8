import {formatPages} from '../documents/presentation.ts';
import type {MaterialClassificationNote} from '../documents/types.ts';

export type AdoptionFilter = 'all' | 'pending' | 'adopt' | 'excluded';
/** What the file list says when automatic classification found more than one material type in one file. A split file
 * waits for the Maker to choose one type for the whole file; a file read as its majority type names the parts set aside. */
export function classificationNotice(note: MaterialClassificationNote, label: (typeId: string) => string) {
  const pages = (values: number[]) => `第 ${formatPages(values)} 页`;
  if (note.state === 'mixed') {
    const paged = note.parts.every(part => part.pageNumbers.length > 0);
    const found = paged ? note.parts.map(part => `${pages(part.pageNumbers)}识别为${label(part.typeId)}`).join('，') : `文件内容识别为${note.parts.map(part => label(part.typeId)).join('、')}`;
    return {tone: 'warning' as const, typeText: '类型待确认', text: `${found}。确认整份文件的材料类型后再提取字段。`, action: '确认材料类型'};
  }
  const paged = note.minority.every(part => part.pageNumbers.length > 0);
  const aside = paged ? note.minority.map(part => `${pages(part.pageNumbers)}另识别为${label(part.typeId)}`).join('，') : `部分内容另识别为${note.minority.map(part => label(part.typeId)).join('、')}`;
  return {tone: 'muted' as const, typeText: null, text: `${aside}，整份文件已按多数${paged ? '页面' : '内容'}的类型处理。`, action: '核对类型'};
}
/** Groups for the materials list filter: no decision yet, adopted, or rejected/superseded. */
export function adoptionGroup(operation?: 'adopt' | 'reject' | 'superseded'): Exclude<AdoptionFilter, 'all'> {return !operation ? 'pending' : operation === 'adopt' ? 'adopt' : 'excluded';}
export function shortVersion(value: string, versions: string[]) {
  let length = 8;
  const shorten = (version: string) => version.length > length * 2 + 1 ? `${version.slice(0, length)}…${version.slice(-length)}` : version;
  while (versions.some(version => version !== value && shorten(version) === shorten(value))) length += 4;
  return shorten(value);
}
