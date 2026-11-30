import { apiFetch } from './client'
import type { TicketUpdate } from './tickets'

/** Mirrors app.api.escalations.EscalationView. No amount. */
export type Escalation = {
  ticket_id: string
  status: string
  category: string
  product_names: string[]
  resolution_message: string | null
  /** Customer description. Display only. Not refund evidence. */
  summary: string
  messages: TicketUpdate[]
}

export type EscalationReply = {
  body: string
  idempotency_key: string
}

export type EscalationResolve = {
  note: string
  idempotency_key: string
}

export function listEscalations(): Promise<Escalation[]> {
  return apiFetch<Escalation[]>('/escalations')
}

export function getEscalation(ticketId: string): Promise<Escalation> {
  return apiFetch<Escalation>(`/escalations/${ticketId}`)
}

export function replyToEscalation(
  ticketId: string,
  body: EscalationReply,
): Promise<Escalation> {
  return apiFetch<Escalation>(`/escalations/${ticketId}/replies`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function resolveEscalation(
  ticketId: string,
  body: EscalationResolve,
): Promise<Escalation> {
  return apiFetch<Escalation>(`/escalations/${ticketId}/resolve`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}
