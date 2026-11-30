import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { ApiError } from '../api'
import {
  decideReplacement,
  fetchReviewPhotograph,
  getReplacementReview,
  type ReplacementDecisionName,
  type ReplacementReview,
} from '../api/replacementReviews'
import { InlineAlert } from '../components/InlineAlert'
import { productNamesText } from '../lib/productLabel'

function fulfillmentLine(status: string | null): string {
  if (status === 'dispatched') {
    return 'Fulfillment: dispatched. The warehouse confirmed it was sent.'
  }
  if (status === 'unknown') {
    return 'Fulfillment: unknown. The outcome is not confirmed. It has not shipped.'
  }
  if (status === 'failed') return 'Fulfillment: failed. It has not shipped.'
  if (status === 'accepted') return 'Fulfillment: accepted. It has not shipped.'
  if (status === 'pending') return 'Fulfillment: pending. It has not shipped.'
  return 'Fulfillment: not started. It has not shipped.'
}

/**
 * One photographed damage report. The summary is the customer's own words.
 * Approve records a request. It does not ship an item or refund the order.
 */
export function ReplacementReviewDetailPage() {
  const { reportId = '' } = useParams()
  const [row, setRow] = useState<ReplacementReview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [photos, setPhotos] = useState<{ id: string; url: string }[]>([])
  const keyRef = useRef(crypto.randomUUID())

  useEffect(() => {
    let cancelled = false
    getReplacementReview(reportId)
      .then((review) => {
        if (!cancelled) setRow(review)
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.detail : 'Could not load this report')
        }
      })
    return () => {
      cancelled = true
    }
  }, [reportId])

  useEffect(() => {
    const current = row
    if (current === null || current.photographs.length === 0) return
    let cancelled = false
    const created: string[] = []
    void (async () => {
      const next: { id: string; url: string }[] = []
      for (const photograph of current.photographs) {
        try {
          const blob = await fetchReviewPhotograph(reportId, photograph.id)
          const url = URL.createObjectURL(blob)
          created.push(url)
          next.push({ id: photograph.id, url })
        } catch {
          // The count still shows when one preview cannot be loaded.
        }
      }
      if (cancelled) {
        for (const url of created) URL.revokeObjectURL(url)
        return
      }
      setPhotos(next)
    })()
    return () => {
      cancelled = true
      for (const url of created) URL.revokeObjectURL(url)
    }
  }, [reportId, row])

  async function submit(decision: ReplacementDecisionName) {
    const text = note.trim()
    if (text === '' || busy) return
    setBusy(true)
    setError(null)
    try {
      const next = await decideReplacement(reportId, {
        decision,
        note: text,
        idempotency_key: keyRef.current,
      })
      setRow(next)
      setNote('')
      keyRef.current = crypto.randomUUID()
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.detail : 'Could not record the decision')
    } finally {
      setBusy(false)
    }
  }

  const open = row !== null && (row.status === 'ready_for_review' || row.status === 'more_evidence')

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Link to="/review/replacements" className="text-sm font-medium text-accent hover:underline">
          Back to replacements
        </Link>
        <h1 className="mt-2 font-brand text-2xl font-semibold text-ink">Damage report</h1>
      </div>

      {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}

      {row === null && error === null ? (
        <p className="text-sm text-text-muted">Loading report…</p>
      ) : null}

      {row !== null ? (
        <div className="flex flex-col gap-5">
          <p className="text-sm text-text-muted">
            {productNamesText(row.product_names) ?? '—'}
          </p>
          <p className="text-base leading-relaxed text-ink">{row.resolution_message}</p>
          {row.replacement_status === 'requested' ? (
            <p className="text-sm text-text">{fulfillmentLine(row.fulfillment_status)}</p>
          ) : null}
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-text-muted">
              Customer description
            </p>
            <p className="mt-1 text-sm leading-relaxed text-text">{row.summary}</p>
          </div>
          <p className="text-sm text-text-muted">
            Photographs received: {row.photographs.length}
          </p>
          {photos.length > 0 ? (
            <ul className="flex flex-col gap-3">
              {photos.map((item) => (
                <li key={item.id}>
                  <img
                    src={item.url}
                    alt="Submitted photograph"
                    className="max-h-64 rounded-md border border-line"
                  />
                </li>
              ))}
            </ul>
          ) : null}
          {row.notes.length > 0 ? (
            <ul className="flex flex-col gap-3">
              {row.notes.map((item) => (
                <li key={item.id} className="rounded-md border border-line px-3 py-3">
                  <p className="text-xs font-medium text-text-muted">{item.decision}</p>
                  <p className="mt-1 text-sm leading-relaxed text-text">{item.note}</p>
                </li>
              ))}
            </ul>
          ) : null}
          {open ? (
            <form
              className="flex flex-col gap-3 border-t border-line pt-4"
              onSubmit={(event) => event.preventDefault()}
            >
              <label htmlFor="replacement-note" className="text-sm font-medium text-text">
                Note to the customer
              </label>
              <textarea
                id="replacement-note"
                value={note}
                maxLength={2000}
                disabled={busy}
                onChange={(event) => setNote(event.target.value)}
                className="min-h-24 rounded-md border border-line bg-paper px-3 py-2.5 text-sm text-text outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lamp disabled:opacity-60"
              />
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={busy || note.trim() === ''}
                  onClick={() => void submit('approved')}
                  className="min-h-10 rounded-md bg-accent px-3 py-2 text-sm font-medium text-text-on-ink hover:bg-accent-hover disabled:opacity-60"
                >
                  Approve replacement
                </button>
                <button
                  type="button"
                  disabled={busy || note.trim() === ''}
                  onClick={() => void submit('more_evidence')}
                  className="min-h-10 rounded-md border border-line bg-paper px-3 py-2 text-sm font-medium text-text hover:border-accent disabled:opacity-60"
                >
                  Ask for more information
                </button>
                <button
                  type="button"
                  disabled={busy || note.trim() === ''}
                  onClick={() => void submit('rejected')}
                  className="min-h-10 rounded-md border border-line bg-paper px-3 py-2 text-sm font-medium text-text hover:border-accent disabled:opacity-60"
                >
                  Reject
                </button>
              </div>
            </form>
          ) : (
            <p className="text-sm text-text-muted">This report already has a final decision.</p>
          )}
        </div>
      ) : null}
    </div>
  )
}
