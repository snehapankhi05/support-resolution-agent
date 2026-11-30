import { apiFetch } from './client'

/** Mirrors app.schemas.customer.TicketCategory. */
export type TicketCategory = 'order_status' | 'refund_request' | 'damaged_item'

export const TICKET_CATEGORIES: readonly TicketCategory[] = [
  'order_status',
  'refund_request',
  'damaged_item',
] as const

/** Mirrors app.schemas.customer.TicketCreate — no customer_id. */
export type TicketCreate = {
  order_id: string
  category: TicketCategory
  summary: string
}

/** Mirrors app.schemas.customer.PhotographSummary. Bytes are not included. */
export type PhotographSummary = {
  id: string
  content_type: string
  byte_size: number
  created_at: string
}

/** Mirrors app.schemas.customer.TicketUpdate. No staff id. */
export type TicketUpdate = {
  id: string
  kind: 'specialist_reply' | 'resolution_note'
  body: string
  created_at: string
}

/** Mirrors app.schemas.customer.TicketResponse. */
export type Ticket = {
  id: string
  order_id: string | null
  category: string
  status: string
  summary: string
  refund_status: string | null
  message: string | null
  /** Catalog names for the linked order. Display only. */
  product_names?: string[]
  /** Specialist replies. Absent on older fixtures. Not a refund outcome. */
  updates?: TicketUpdate[]
  /** Server deadline for a damage photograph. Absent for other cases. */
  photograph_deadline?: string | null
  /** True only while the server still accepts a photograph. */
  photograph_upload_open?: boolean
  /** Accepted photographs. Bytes are loaded separately. */
  photographs?: PhotographSummary[]
  /** True while a specialist can still decide this damage report. */
  replacement_review_open?: boolean
  /** True while an approved replacement has no confirmed warehouse end. */
  replacement_fulfillment_open?: boolean
  /** Specialist notes. The staff id is not included. */
  review_notes?: ReviewNote[]
}

/** Mirrors app.schemas.customer.ReviewNote. */
export type ReviewNote = {
  id: string
  decision: 'more_evidence' | 'approved' | 'rejected'
  note: string
  created_at: string
}

/** Customer-facing badge. The stored status value stays unchanged. */
export function ticketStatusLabel(
  status: string,
  acceptedPhotographs = 0,
  reviewOpen = false,
): string {
  if (status === 'escalated') return 'Awaiting specialist review'
  if (reviewOpen) return 'Under review'
  if (status === 'awaiting_customer') {
    return acceptedPhotographs > 0 ? 'Photograph received' : 'Photograph required'
  }
  return `Ticket: ${status}`
}

export const ESCALATION_WAIT_EXPLANATION =
  'Your report has been received. A specialist will review it. This is not an approval of a refund or a replacement.'

export function createTicket(body: TicketCreate): Promise<Ticket> {
  return apiFetch<Ticket>('/tickets', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function listTickets(): Promise<Ticket[]> {
  return apiFetch<Ticket[]>('/tickets')
}

export function getTicket(ticketId: string): Promise<Ticket> {
  return apiFetch<Ticket>(`/tickets/${ticketId}`)
}

export function categoryLabel(category: string): string {
  switch (category) {
    case 'order_status':
      return 'Order status'
    case 'refund_request':
      return 'Refund request'
    case 'damaged_item':
      return 'Damaged item'
    default:
      return category
  }
}
