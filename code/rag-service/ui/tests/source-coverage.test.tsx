import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import Coverage from '../src/SourceCoverage'

it('does not treat an old record without a manifest as complete', () => {
  render(<Coverage />)
  expect(screen.getByText(/未记录附件\/外链清单/)).toBeTruthy()
})

it('explains observed references and renders untrusted names and targets as plain text', () => {
  const { container } = render(<Coverage summary={{ version: 'source-references-v1', inspection: 'observed', completeness: 'not_proven', observed: { embedded_file: 2, link: 1, text_mention: 0, unexpanded_object: 0 } }}
    manifest={{ version: 'source-references-v1', inspection: 'observed', targets_fetched: false, embedded_bodies_read: false, entries: [{ kind: 'embedded_file', location: 'container', label: '../../same.txt<script>bad()</script>', body_read: false }, { kind: 'link', location: 'page:1', target_hint: 'javascript:bad()', body_read: false }] }} />)
  expect(screen.getByText(/不能证明附件齐全或缺失/)).toBeTruthy()
  expect(screen.getByText(/未自动展开附件或访问链接/)).toBeTruthy()
  fireEvent.click(screen.getByText('查看附件与链接登记'))
  expect(screen.getByText(/same.txt<script>/)).toBeTruthy()
  expect(screen.getByText(/javascript:bad/)).toBeTruthy()
  expect(container.querySelector('a, script')).toBeNull()
})

it('keeps incomplete inspection explicit even with zero observed entries', () => {
  render(<Coverage summary={{ version: 'source-references-v1', inspection: 'partial', completeness: 'not_proven', observed: { embedded_file: 0, link: 0, text_mention: 0, unexpanded_object: 0 } }} />)
  expect(screen.getByText(/登记未完成/)).toBeTruthy()
  expect(screen.getByText(/不能证明附件齐全或缺失/)).toBeTruthy()
})
