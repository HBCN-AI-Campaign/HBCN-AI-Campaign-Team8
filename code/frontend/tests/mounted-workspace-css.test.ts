import {readFileSync} from 'node:fs'
import {resolve} from 'node:path'
import {expect,it} from 'vitest'

it('uses Content available height and retains desktop/mobile clearance above expanded assistant',()=>{
  const css=readFileSync(resolve('src/views/task-object/TaskReviewWorkspace.css'),'utf8')
  expect(css).toContain('height: var(--loan-workspace-height, calc(100dvh - 64px))')
  expect(css).toContain('top: calc(var(--loan-header-bottom, 48px) + 12px)')
  expect(css).toContain('top: calc(var(--loan-header-bottom, 48px) + 6px)')
  expect(css).not.toMatch(/top:\s*(60|54)px/)
})

it('mobile portal overlay respects the same boundary instead of overriding it to 64px',()=>{
  const css=readFileSync(resolve('src/assistant/assistant-panels.css'),'utf8')
  expect(css).toContain('.assistant-float-drawer{top:var(--loan-header-bottom,64px)!important}')
  expect(css).not.toContain('.assistant-float-drawer{top:64px!important}')
})
