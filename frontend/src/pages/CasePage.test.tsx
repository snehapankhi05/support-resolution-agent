/** @vitest-environment jsdom */
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Ticket } from '../api/tickets'
import { POLL_INTERVAL_MS } from '../lib/casePolling'
import { CasePage } from './CasePage'

const getTicket = vi.fn()

vi.mock('../api/tickets', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/tickets')>()
  return {
    ...actual,
    getTicket: (...args: unknown[]) => getTicket(...args),
  }
})

function ticket(partial: Partial<Ticket> & Pick<Ticket, 'message' | 'status'>): Ticket {
  return {
    id: 'ticket-1',
    order_id: 'order-1',
    category: 'order_status',
    summary: 'Where is my order?',
    refund_status: null,
    ...partial,
  }
}

function renderCase(ticketId = 'ticket-1') {
  return render(
    <MemoryRouter initialEntries={[`/cases/${ticketId}`]}>
      <Routes>
        <Route path="/cases/:ticketId" element={<CasePage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('CasePage message and polling wiring', () => {
  beforeEach(() => {
    getTicket.mockReset()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllTimers()
  })

  it('shows reserved null-message copy while refund is reserved', async () => {
    getTicket.mockResolvedValue(
      ticket({
        message: null,
        status: 'awaiting_approval',
        refund_status: 'reserved',
        category: 'refund_request',
      }),
    )

    renderCase()

    expect(
      await screen.findByText('Payment processing — not confirmed yet.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Checking for updates…')).toBeInTheDocument()
  })

  it('stops polling when the ticket is settled', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    getTicket.mockResolvedValue(
      ticket({
        message: 'The latest order status is delivered.',
        status: 'open',
        refund_status: null,
      }),
    )

    renderCase()

    expect(
      await screen.findByText('The latest order status is delivered.'),
    ).toBeInTheDocument()
    expect(
      screen.queryByText('Checking for updates…'),
    ).not.toBeInTheDocument()
    expect(getTicket).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS.fast * 3)
    })

    expect(getTicket).toHaveBeenCalledTimes(1)
  })

  it('Refresh fetches again without waiting for the poll timer', async () => {
    vi.useRealTimers()
    const user = userEvent.setup()
    getTicket.mockResolvedValue(
      ticket({
        message: 'The latest order status is delivered.',
        status: 'open',
      }),
    )

    renderCase()
    await screen.findByText('The latest order status is delivered.')
    expect(getTicket).toHaveBeenCalledTimes(1)

    await user.click(screen.getByRole('button', { name: 'Refresh' }))

    await waitFor(() => {
      expect(getTicket).toHaveBeenCalledTimes(2)
    })
  })

  it('shows an escalated case as awaiting review and keeps checking', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    getTicket.mockResolvedValue(
      ticket({
        message: 'A support specialist will review your case.',
        status: 'escalated',
        category: 'damaged_item',
        updates: [
          {
            id: 'message-1',
            kind: 'specialist_reply',
            body: 'We are looking at the headphones.',
            created_at: '2026-11-28T12:00:00Z',
          },
        ],
      }),
    )

    renderCase()

    expect(await screen.findByText('Awaiting specialist review')).toBeInTheDocument()
    expect(screen.getByText(/not an approval of a refund or a replacement/)).toBeInTheDocument()
    expect(screen.getByText('We are looking at the headphones.')).toBeInTheDocument()
    expect(screen.getByText('Checking again every 10 seconds…')).toBeInTheDocument()
    expect(getTicket).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_INTERVAL_MS.slow)
    })

    expect(getTicket).toHaveBeenCalledTimes(2)
  })

  it('shows the photograph upload only while the server says it is open', async () => {
    getTicket.mockResolvedValue(
      ticket({
        message:
          'Your damage report was recorded. A photograph is required within 24 hours of this report. This is not an approval of a replacement.',
        status: 'awaiting_customer',
        category: 'damaged_item',
        photograph_upload_open: true,
        photograph_deadline: '2026-11-09T15:00:00Z',
        photographs: [],
      }),
    )

    renderCase()

    expect(await screen.findByRole('button', { name: 'Choose photograph' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Upload photograph' })).toBeInTheDocument()
    expect(screen.queryByText(/choose file/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/no file chosen/i)).not.toBeInTheDocument()
    expect(screen.getByText('Photograph deadline (UTC): 2026-11-09T15:00:00Z')).toBeInTheDocument()
    expect(screen.getByText('Photograph required')).toBeInTheDocument()
    expect(screen.getByText('Checking again every 10 seconds…')).toBeInTheDocument()
  })
})
