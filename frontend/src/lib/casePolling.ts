import type { Ticket } from '../api/tickets'

export type PollMode = 'fast' | 'slow' | 'stop'

export const POLL_INTERVAL_MS = {
  fast: 1500,
  slow: 10_000,
} as const

type TicketPollFields = Pick<
  Ticket,
  | 'message'
  | 'refund_status'
  | 'status'
  | 'photograph_upload_open'
  | 'replacement_review_open'
  | 'replacement_fulfillment_open'
>

/**
 * Decide whether CasePage should poll fast, slow, or stop.
 *
 * Corrects the blueprint “null message + awaiting_approval” row: the API usually
 * returns a non-null awaiting-approval sentence, so status alone keeps polling.
 */
export function pollingMode(ticket: TicketPollFields): PollMode {
  const { message, refund_status: refund, status } = ticket

  if (refund === 'unknown') return 'slow'

  if (refund === 'reserved' || refund === 'submitted' || refund === 'processing') {
    return 'fast'
  }

  if (refund === 'succeeded' || refund === 'failed') return 'stop'

  // An approved replacement stays resolved while the warehouse result is still open.
  if (ticket.replacement_fulfillment_open) return 'slow'

  if (status === 'resolved') return 'stop'

  // A specialist can still reply. Slow polling picks up that message.
  if (status === 'escalated') return 'slow'

  if (status === 'awaiting_approval') return 'fast'

  // A damage report can still close when the photograph window ends.
  if (status === 'awaiting_customer') {
    if (ticket.replacement_review_open) return 'slow'
    return ticket.photograph_upload_open ? 'slow' : 'stop'
  }

  if (message === null && status === 'open') return 'fast'

  // Non-null message, no refund row: order-status / ineligible / reject, etc.
  if (message !== null && refund === null) return 'stop'

  // Odd shapes with no message keep looking.
  if (message === null) return 'fast'

  return 'stop'
}

export type NullMessageHint = 'starting' | 'reserved' | 'generic'

/** Copy when API message is null — never invent a payment outcome. */
export function nullMessageHint(ticket: TicketPollFields): NullMessageHint {
  if (ticket.refund_status === 'reserved') return 'reserved'
  if (ticket.status === 'open') return 'starting'
  return 'generic'
}

/** Truth table for the corrected polling rules. */
export const POLL_MODE_FIXTURES: ReadonlyArray<{
  name: string
  ticket: TicketPollFields
  expect: PollMode
}> = [
  {
    name: 'early open null message',
    ticket: { message: null, refund_status: null, status: 'open' },
    expect: 'fast',
  },
  {
    name: 'awaiting approval with API sentence',
    ticket: {
      message: 'Your refund request is awaiting approval.',
      refund_status: null,
      status: 'awaiting_approval',
    },
    expect: 'fast',
  },
  {
    name: 'reserved null message',
    ticket: { message: null, refund_status: 'reserved', status: 'awaiting_approval' },
    expect: 'fast',
  },
  {
    name: 'submitted with processing sentence',
    ticket: {
      message: 'The payment service accepted your refund request. Processing is still pending.',
      refund_status: 'submitted',
      status: 'open',
    },
    expect: 'fast',
  },
  {
    name: 'processing',
    ticket: {
      message: 'The payment service accepted your refund request. Processing is still pending.',
      refund_status: 'processing',
      status: 'resolved',
    },
    expect: 'fast',
  },
  {
    name: 'unknown slow',
    ticket: {
      message: "I couldn't confirm the refund outcome yet. The case is being checked.",
      refund_status: 'unknown',
      status: 'open',
    },
    expect: 'slow',
  },
  {
    name: 'succeeded stops even if ticket still open',
    ticket: {
      message: 'Your refund of ₹2,499 has been confirmed.',
      refund_status: 'succeeded',
      status: 'open',
    },
    expect: 'stop',
  },
  {
    name: 'failed stops',
    ticket: {
      message: 'The refund could not be completed.',
      refund_status: 'failed',
      status: 'open',
    },
    expect: 'stop',
  },
  {
    name: 'resolved ticket stops',
    ticket: { message: null, refund_status: null, status: 'resolved' },
    expect: 'stop',
  },
  {
    name: 'escalated keeps polling slowly',
    ticket: {
      message: 'A support specialist will review your case.',
      refund_status: null,
      status: 'escalated',
    },
    expect: 'slow',
  },
  {
    name: 'reject message on reopened open ticket',
    ticket: {
      message: 'A reviewer declined this refund request.',
      refund_status: null,
      status: 'open',
    },
    expect: 'stop',
  },
  {
    name: 'order status sentence',
    ticket: {
      message: 'The latest order status is delivered.',
      refund_status: null,
      status: 'open',
    },
    expect: 'stop',
  },
  {
    name: 'damage report still accepts a photograph',
    ticket: {
      message: 'Your damage report was recorded. A photograph is required within 24 hours of this report. This is not an approval of a replacement.',
      refund_status: null,
      status: 'awaiting_customer',
      photograph_upload_open: true,
    },
    expect: 'slow',
  },
  {
    name: 'damage report is waiting for a specialist',
    ticket: {
      message:
        'A specialist is reviewing your damage photographs. This is not an approval of a replacement.',
      refund_status: null,
      status: 'awaiting_customer',
      photograph_upload_open: false,
      replacement_review_open: true,
    },
    expect: 'slow',
  },
  {
    name: 'approved replacement is still with the warehouse',
    ticket: {
      message: 'A replacement has been requested. It has not shipped. This is not a refund.',
      refund_status: null,
      status: 'resolved',
      replacement_fulfillment_open: true,
    },
    expect: 'slow',
  },
  {
    name: 'damage report photograph window is closed',
    ticket: {
      message: 'Your photograph was received. You can add another until the same 24-hour deadline. This is not an approval of a replacement.',
      refund_status: null,
      status: 'awaiting_customer',
      photograph_upload_open: false,
    },
    expect: 'stop',
  },
]

export function pollModeFixtureFailures(): string[] {
  const failures: string[] = []
  for (const row of POLL_MODE_FIXTURES) {
    const got = pollingMode(row.ticket)
    if (got !== row.expect) {
      failures.push(`${row.name}: expected ${row.expect}, got ${got}`)
    }
  }
  return failures
}
