import {SkillPanel} from './SkillPanel'
import type {AssistantSkill} from './types'
interface Props {open:boolean;disabled?:boolean;selectedSkillId?:string;onClose:()=>void;onChoose:(skill?:AssistantSkill)=>void;onRefreshSkills:()=>Promise<AssistantSkill[]>}
export function SkillLibraryDrawer({open,disabled=false,selectedSkillId,onClose,onChoose,onRefreshSkills}:Props){
 return <SkillPanel open={open} disabled={disabled} selectedId={selectedSkillId} onClose={onClose} onSelect={(_id,skill)=>onChoose(skill)} onChanged={async()=>{await onRefreshSkills()}}/>
}
