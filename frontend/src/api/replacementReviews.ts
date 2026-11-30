import { ApiError } from './errors'
import { apiFetch } from './client'
import type { PhotographSummary } from './tickets'
import { clearAccessToken, getAccessToken } from './token'

/** Mirrors a replacement-review queue row. The summary is untrusted text. */
export type ReplacementReviewSummary = {
  report_id: string
  ticket_id: string
  status: string
  reported_at: string
  product_names: string[]
  summary: string
  resolution_message: string | null
  photograph_count: number
}

export type ReplacementReviewNote = {
  id: string
  decision: string
  note: string
  created_at: string
}

/** One photographed damage report. Bytes are loaded separately. */
export type ReplacementReview = {
  report_id: string
  ticket_id: string
  status: string
  reported_at: string
  photograph_deadline: string
  product_names: string[]
  summary: string
  resolution_message: string | null
  photographs: PhotographSummary[]
  notes: ReplacementReviewNote[]
  replacement_status: string | null
  fulfillment_status: string | null
  provider_reference: string | null
}

export type ReplacementDecisionName = 'more_evidence' | 'approved' | 'rejected'

export function listReplacementReviews(): Promise<ReplacementReviewSummary[]> {
  return apiFetch<ReplacementReviewSummary[]>('/replacement-reviews')
}

export function getReplacementReview(reportId: string): Promise<ReplacementReview> {
  return apiFetch<ReplacementReview>(`/replacement-reviews/${reportId}`)
}

export function decideReplacement(
  reportId: string,
  body: { decision: ReplacementDecisionName; note: string; idempotency_key: string },
): Promise<ReplacementReview> {
  return apiFetch<ReplacementReview>(`/replacement-reviews/${reportId}/decision`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

/** Load one review photograph with the bearer token. */
export async function fetchReviewPhotograph(reportId: string, photographId: string): Promise<Blob> {
  const headers = new Headers()
  const token = getAccessToken()
  if (token !== null) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  let response: Response
  try {
    response = await fetch(
      `/replacement-reviews/${reportId}/photographs/${photographId}`,
      { headers },
    )
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Network request failed'
    throw new ApiError(0, message)
  }
  if (response.status === 401) {
    clearAccessToken()
    throw new ApiError(401, 'authentication required')
  }
  if (!response.ok) {
    throw new ApiError(response.status, 'Could not load photograph')
  }
  return response.blob()
}
