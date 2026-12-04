import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { MessageInstance } from 'antd/es/message/interface'
import type { TaskDetail } from '@/types'
import { usePdfLocator } from '@/views/task-object/hooks/usePdfLocator'

it('clears the selected field when changing material, returning to it, replacing its file, or changing case', () => {
  const message = { info: vi.fn() } as unknown as MessageInstance
  const detail = { task_code: 'SCOPE', documents: [] } as unknown as TaskDetail
  const { result, rerender } = renderHook(({ task, scope }) => usePdfLocator(task, message, scope), {
    initialProps: { task: detail, scope: '[1,"original-a.pdf"]' },
  })
  const source = { doc_code: 'A', pdf_file: 'original-a.pdf', page: 3, bbox: [.1, .2, .3, .4] }
  act(() => result.current.locateRow(source))
  expect(result.current.pdfSource).toEqual(source)
  rerender({ task: detail, scope: '[2,"original-b.pdf"]' })
  expect(result.current.pdfSource).toBeNull()
  rerender({ task: detail, scope: '[1,"original-a.pdf"]' })
  expect(result.current.pdfSource).toBeNull()
  act(() => result.current.locateRow(source))
  rerender({ task: detail, scope: '[1,"replacement-a.pdf"]' })
  expect(result.current.pdfSource).toBeNull()
  act(() => result.current.locateRow(source))
  rerender({ task: { ...detail, task_code: 'OTHER' }, scope: '[1,"replacement-a.pdf"]' })
  expect(result.current.pdfSource).toBeNull()
})
