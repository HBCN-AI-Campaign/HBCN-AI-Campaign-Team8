import { render, screen, cleanup } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import MaterialSidebar from '@/views/task-object/MaterialSidebar'
import type { DocumentOut } from '@/types'
import type { GraphNode, SupportNode } from '@/views/task-object/hooks/useObjectGraph'

afterEach(cleanup)
const doc = (id: number, type_code = 'COMMERCIAL_CONTRACT'): DocumentOut => ({ id, type_code, doc_code: `fixture-${id}`, fields: {}, pdf_file: null })
const support = (document: DocumentOut): SupportNode => ({ doc: document, title: '', typeLabel: '', status: 'none', matchedPaymentCodes: ['nonexistent'] })
const payment = (id: number, matchedSupports: SupportNode[]): GraphNode => ({ key: `payment-${id}`, kind: 'payment', level: 3, title: '', status: 'none', doc: doc(id, 'PAYMENT_INSTRUCTION'), matchedSupports })

describe('material candidate navigation (offline)', () => {
  it('shows a candidate shared by payments once, outside both payment branches', () => {
    const candidate = support(doc(3))
    const nodes = [payment(1, [candidate, candidate]), payment(2, [candidate])]
    render(<MaterialSidebar documents={[nodes[0].doc!, nodes[1].doc!, candidate.doc]} nodes={nodes} supports={[candidate]} selectedId={null} onSelect={() => {}} />)
    const buttons = screen.getAllByRole('button').filter(button => button.title.includes('fixture-3'))
    expect(buttons).toHaveLength(1)
    expect(buttons[0].closest('.mt-branch')).toBeNull()
    expect(buttons[0].title).toContain('待核实')
  })
  it('keeps unique candidates under payment and stale references accessible as unassigned', () => {
    const unique = support(doc(3)); const stale = support(doc(4))
    const node = payment(1, [unique])
    render(<MaterialSidebar documents={[node.doc!, unique.doc, stale.doc]} nodes={[node]} supports={[unique, stale]} selectedId={null} onSelect={() => {}} />)
    const buttons = screen.getAllByRole('button')
    expect(buttons.find(button => button.title.includes('fixture-3'))?.closest('.mt-branch')).toBeTruthy()
    expect(buttons.find(button => button.title.includes('fixture-4'))?.closest('section')?.textContent).toContain('未归属材料')
    expect(screen.getAllByText('未提供原件')).toHaveLength(3)
  })
})
