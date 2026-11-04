import AssistantView, { type WorkbenchAssistantContext } from '../AssistantView'

export type { WorkbenchAssistantContext }
export interface WorkbenchAssistantProps {
  taskCode: string
  context?: WorkbenchAssistantContext
  onCollapse?: () => void
  onExpand?: () => void
  expanded?: boolean
}

export default function WorkbenchAssistant(props: WorkbenchAssistantProps) {
  return <AssistantView key={props.taskCode} floating workbench {...props} />
}
