/** @vitest-environment jsdom */
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { Escalation } from '../api/escalations'
import { EscalationDetailPage } from './EscalationDetailPage'

const getEscalation = vi.fn()
const replyToEscalation = vi.fn()
const resolveEscalation = vi.fn()

vi.mock('../api/escalations', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/escalations')>()
  return {
    ...actual,
    getEscalation: (...args: unknown[]) => getEscalation(...args),
    replyToEscalation: (...args: unknown[]) => replyToEscalation(...args),
    resolveEscalation: (...args: unknown[]) => resolveEscalation(...args),
  }
})

const escalated: Escalation = {
  ticket_id: 'ticket-1',
  status: 'escalated',
  category: 'damaged_item',
  product_names: ['Headphones'],
  resolution_message: 'A support specialist will review your case.',
  summary: 'The headphones arrived cracked.',
  messages: [],
}

function renderDetail() {
  return render(
    <MemoryRouter initialEntries={['/review/escalations/ticket-1']}>
      <Routes>
        <Route path="/review/escalations/:ticketId" element={<EscalationDetailPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('EscalationDetailPage', () => {
  beforeEach(() => {
    getEscalation.mockReset()
    replyToEscalation.mockReset()
    resolveEscalation.mockReset()
    getEscalation.mockResolvedValue(escalated)
  })

  it('shows the category, product, and stored sentence without a refund decision', async () => {
    renderDetail()

    expect(await screen.findByRole('heading', { name: 'Headphones' })).toBeTruthy()
    expect(screen.getAllByText('Damaged item').length).toBeGreaterThan(0)
    expect(screen.getByText('A support specialist will review your case.')).toBeTruthy()
    expect(screen.getByText('The headphones arrived cracked.')).toBeTruthy()
    expect(screen.getByText(/not refund evidence/i)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Send reply' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Mark reviewed' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Reject' })).toBeNull()
    expect(screen.queryByText(/₹/)).toBeNull()
  })

  it('sends the reply text and shows it without an amount', async () => {
    const user = userEvent.setup()
    replyToEscalation.mockResolvedValue({
      ...escalated,
      messages: [
        {
          id: 'message-1',
          kind: 'specialist_reply',
          body: 'We are looking at the cracked headphones.',
          created_at: '2026-11-28T12:00:00Z',
        },
      ],
    })
    renderDetail()
    await screen.findByRole('button', { name: 'Send reply' })

    await user.type(
      screen.getByLabelText('Reply to the customer'),
      'We are looking at the cracked headphones.',
    )
    await user.click(screen.getByRole('button', { name: 'Send reply' }))

    expect(await screen.findByText('We are looking at the cracked headphones.')).toBeTruthy()
    expect(replyToEscalation).toHaveBeenCalledTimes(1)
    const body = replyToEscalation.mock.calls[0][1] as {
      body: string
      idempotency_key: string
    }
    expect(body.body).toBe('We are looking at the cracked headphones.')
    expect(body.idempotency_key).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,
    )
    expect(body).not.toHaveProperty('amount_minor')
  })
})
