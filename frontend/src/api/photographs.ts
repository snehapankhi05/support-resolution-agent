import { ApiError } from './errors'
import { clearAccessToken, getAccessToken } from './token'
import type { PhotographSummary } from './tickets'
import { apiFetch } from './client'

export function uploadPhotograph(ticketId: string, file: File): Promise<PhotographSummary> {
  const body = new FormData()
  body.set('file', file)
  return apiFetch<PhotographSummary>(`/tickets/${ticketId}/photographs`, {
    method: 'POST',
    body,
  })
}

/** Load one photograph with the bearer token. An image tag cannot send that header. */
export async function fetchPhotograph(ticketId: string, photographId: string): Promise<Blob> {
  const headers = new Headers()
  const token = getAccessToken()
  if (token !== null) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  let response: Response
  try {
    response = await fetch(`/tickets/${ticketId}/photographs/${photographId}`, { headers })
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
