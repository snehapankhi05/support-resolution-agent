import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { ApiError } from '../api'
import { listReplacementReviews, type ReplacementReviewSummary } from '../api/replacementReviews'
import { productNamesText } from '../lib/productLabel'

/**
 * Photographed damage reports whose 24-hour window has ended.
 * This is not the refund queue and not the escalations inbox.
 */
export function ReplacementReviewsPage() {
  const [rows, setRows] = useState<ReplacementReviewSummary[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)

  const load = useCallback(async (manual: boolean) => {
    if (manual) setRefreshing(true)
    try {
      const list = await listReplacementReviews()
      setRows(list)
      setError(null)
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.detail : 'Could not load replacement reviews')
      if (!manual) setRows(null)
    } finally {
      if (manual) setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    listReplacementReviews()
      .then((list) => {
        if (!cancelled) setRows(list)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setRows(null)
        setError(err instanceof ApiError ? err.detail : 'Could not load replacement reviews')
      })
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-brand text-2xl font-semibold text-ink">Replacements</h1>
          <p className="mt-1 text-sm text-text-muted">
            Damage reports with a photograph whose 24-hour window has ended. A decision here
            does not refund the order or ship a replacement.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load(true)}
          disabled={refreshing}
          aria-busy={refreshing}
          className="min-h-10 rounded-md border border-line bg-paper px-3 py-2 text-sm font-medium text-text hover:border-accent disabled:opacity-60"
        >
          {refreshing ? 'Refreshing…' : 'Refresh'}
        </button>
      </header>

      {error ? (
        <p
          role="alert"
          className="rounded-md border border-danger/20 bg-danger-soft px-3 py-2 text-sm text-danger"
        >
          {error}{' '}
          <button type="button" className="font-medium underline" onClick={() => void load(true)}>
            Retry
          </button>
        </p>
      ) : null}

      {rows === null && error === null ? (
        <p className="text-sm text-text-muted" aria-live="polite">
          Loading replacement reviews…
        </p>
      ) : null}

      {rows !== null && rows.length === 0 ? (
        <p className="rounded-md border border-line bg-fog/60 px-4 py-8 text-center text-sm text-text-muted">
          No damage reports are ready for review.
        </p>
      ) : null}

      {rows !== null && rows.length > 0 ? (
        <ul className="flex flex-col gap-3">
          {rows.map((row) => {
            const product = productNamesText(row.product_names)
            return (
              <li key={row.report_id}>
                <Link
                  to={`/review/replacements/${row.report_id}`}
                  className="block rounded-lg border border-line px-4 py-3 text-sm hover:border-accent"
                >
                  <p className="font-medium text-text">{product ?? '—'}</p>
                  <p className="mt-1 text-text-muted">
                    {row.photograph_count} photograph{row.photograph_count === 1 ? '' : 's'}
                  </p>
                  <p className="mt-2 text-text">
                    {row.resolution_message ?? 'No stored message.'}
                  </p>
                </Link>
              </li>
            )
          })}
        </ul>
      ) : null}
    </div>
  )
}
