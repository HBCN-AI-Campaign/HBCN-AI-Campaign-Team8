import { useEffect, useState, type ReactNode } from 'react'
import { Collapse } from 'antd'
import type { CollapseProps } from 'antd'

// Reading choices belong to the task/section, not to a result batch or risk.
export function ReviewCollapse({ items = [], defaults = [], ready, focusedKey, focusRequest, className }: {
  items: NonNullable<CollapseProps['items']>; defaults?: string[]; ready: boolean
  focusedKey?: string | null; focusRequest?: number; className?: string
}) {
  const [choices, setChoices] = useState<Record<string, boolean>>({})
  const signature = JSON.stringify(items.map(item => String(item.key)))
  useEffect(() => {
    if (!ready) return
    setChoices(previous => {
      const next = { ...previous }
      for (const item of items) if (!(String(item.key) in next)) next[String(item.key)] = defaults.includes(String(item.key))
      return next
    })
  }, [ready, signature])
  useEffect(() => {
    if (focusedKey) setChoices(previous => ({ ...previous, [focusedKey]: true }))
  }, [focusedKey, focusRequest])
  return <Collapse className={className} items={items}
    activeKey={items.filter(item => choices[String(item.key)] ?? (ready && defaults.includes(String(item.key)))).map(item => String(item.key))}
    onChange={keys => {
      const active = typeof keys === 'string' ? [keys] : keys
      setChoices(previous => ({ ...previous, ...Object.fromEntries(items.map(item => [String(item.key), active.includes(String(item.key))])) }))
    }} />
}

export function ReviewDisclosure({ initiallyOpen, focused, focusRequest, children, ...props }: {
  initiallyOpen: boolean; focused?: boolean; focusRequest?: number; children: ReactNode; className?: string
}) {
  const [open, setOpen] = useState(initiallyOpen)
  useEffect(() => { if (focused) setOpen(true) }, [focused, focusRequest])
  return <details {...props} open={open} onToggle={event => setOpen(event.currentTarget.open)}>{children}</details>
}
