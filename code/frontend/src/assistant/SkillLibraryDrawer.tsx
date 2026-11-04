import {SkillPanel} from './SkillPanel'
import type {AssistantSkill} from './types'
interface Props {open:boolean;inline?:boolean;disabled?:boolean;selectedSkillId?:string;onClose:()=>void;onChoose:(skill?:AssistantSkill)=>void;onRefreshSkills:()=>Promise<AssistantSkill[]>}
export function SkillLibraryDrawer({open,inline=false,disabled=false,selectedSkillId,onClose,onChoose,onRefreshSkills}:Props){
 return <SkillPanel open={open} inline={inline} disabled={disabled} selectedId={selectedSkillId} onClose={onClose} onSelect={(_id,skill)=>onChoose(skill)} onChanged={async()=>{await onRefreshSkills()}}/>
}
