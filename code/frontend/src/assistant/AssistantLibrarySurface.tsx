import { Drawer, type DrawerProps } from 'antd'

/** The same library content can occupy the workbench pane or its original drawer. */
export function AssistantLibrarySurface({ inline = false, ...props }: DrawerProps & { inline?: boolean }) {
  if (!inline) return <Drawer {...props} />
  return <section className={`hy-inline-library ${props.className || ''}`} hidden={!props.open} aria-label={typeof props.title === 'string' ? props.title : undefined}>
    <div className="hy-inline-library-heading">{props.title}</div>
    <div className="hy-inline-library-body">{props.children}</div>
  </section>
}
