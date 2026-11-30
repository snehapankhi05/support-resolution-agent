import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router-dom'

import { ApiError } from '../api'
import { truncateId } from '../api/orders'
import { fetchPhotograph, uploadPhotograph } from '../api/photographs'
import {
  categoryLabel,
  ESCALATION_WAIT_EXPLANATION,
  getTicket,
  ticketStatusLabel,
  type PhotographSummary,
  type Ticket,
} from '../api/tickets'
import { InlineAlert } from '../components/InlineAlert'
import { StatusBadge } from '../components/StatusBadge'
import {
  POLL_INTERVAL_MS,
  nullMessageHint,
  pollingMode,
  type PollMode,
} from '../lib/casePolling'
import { productNamesText } from '../lib/productLabel'

/**
 * Message-first case tracking with quiet polling (P2.3).
 * Settled / slow / fast rules live in lib/casePolling.ts.
 */
export function CasePage() {
  const { ticketId } = useParams<{ ticketId: string }>()
  const [ticket, setTicket] = useState<Ticket | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [pollNotice, setPollNotice] = useState<string | null>(null)
  const [initialLoading, setInitialLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)

  const ticketRef = useRef<Ticket | null>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const inFlightRef = useRef(false)
  const cancelledRef = useRef(false)

  ticketRef.current = ticket

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  const schedule = useCallback(
    (mode: PollMode, load: () => void) => {
      if (mode === 'stop') return
      clearTimer()
      timerRef.current = setTimeout(load, POLL_INTERVAL_MS[mode])
    },
    [clearTimer],
  )

  const fetchTicket = useCallback(
    async (options: { initial: boolean; manual: boolean }) => {
      if (!ticketId || inFlightRef.current) return
      inFlightRef.current = true
      if (options.manual) setRefreshing(true)

      try {
        const row = await getTicket(ticketId)
        if (cancelledRef.current) return
        setTicket(row)
        setError(null)
        setPollNotice(null)
        schedule(pollingMode(row), () => {
          void fetchTicket({ initial: false, manual: false })
        })
      } catch (err: unknown) {
        if (cancelledRef.current) return
        const detail =
          err instanceof ApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : 'Could not load this case'
        const status = err instanceof ApiError ? err.status : 0

        if (status === 404) {
          clearTimer()
          setError(detail)
          if (options.initial) setTicket(null)
          return
        }

        if (options.initial && ticketRef.current === null) {
          setError(detail)
          setTicket(null)
          return
        }

        setPollNotice(detail)
        const mode = ticketRef.current ? pollingMode(ticketRef.current) : 'fast'
        if (mode === 'stop') return
        schedule(mode === 'slow' ? 'slow' : 'fast', () => {
          void fetchTicket({ initial: false, manual: false })
        })
      } finally {
        inFlightRef.current = false
        if (options.initial) setInitialLoading(false)
        if (options.manual) setRefreshing(false)
      }
    },
    [ticketId, schedule, clearTimer],
  )

  useEffect(() => {
    cancelledRef.current = false
    clearTimer()
    setTicket(null)
    ticketRef.current = null
    setError(null)
    setPollNotice(null)

    if (!ticketId) {
      setError('Case not found')
      setInitialLoading(false)
      return () => {
        cancelledRef.current = true
        clearTimer()
      }
    }

    setInitialLoading(true)
    void fetchTicket({ initial: true, manual: false })

    return () => {
      cancelledRef.current = true
      clearTimer()
    }
  }, [ticketId, fetchTicket, clearTimer])

  function onRefresh() {
    clearTimer()
    void fetchTicket({ initial: false, manual: true })
  }

  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-brand text-2xl font-semibold text-ink">Case</h1>
          <p className="mt-1 font-mono text-xs text-text-muted">
            {ticketId ? truncateId(ticketId) : '—'}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={onRefresh}
            disabled={!ticketId || refreshing || initialLoading}
            aria-busy={refreshing}
            className="min-h-10 rounded-md border border-line bg-paper px-3 py-2 text-sm font-medium text-text hover:border-accent disabled:opacity-60"
          >
            {refreshing ? 'Refreshing…' : 'Refresh'}
          </button>
          <Link
            to="/cases/new"
            className="text-sm font-medium text-accent hover:text-accent-hover"
          >
            Open another case
          </Link>
        </div>
      </header>

      {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}

      {pollNotice && ticket !== null ? (
        <InlineAlert tone="warn">Update paused briefly: {pollNotice}</InlineAlert>
      ) : null}

      {initialLoading && ticket === null && error === null ? (
        <p className="text-sm text-text-muted" aria-live="polite">
          Loading case…
        </p>
      ) : null}

      {ticket !== null ? (
        <CaseBody
          ticket={ticket}
          onUploaded={() => {
            void fetchTicket({ initial: false, manual: true })
          }}
        />
      ) : null}
    </div>
  )
}

function CaseBody({
  ticket,
  onUploaded,
}: {
  ticket: Ticket
  onUploaded: () => void
}) {
  const mode = pollingMode(ticket)
  const hint = ticket.message === null ? nullMessageHint(ticket) : null

  return (
    <section
      className="flex flex-col gap-5 rounded-lg border border-line bg-paper p-5 sm:p-6"
      aria-busy={mode !== 'stop'}
    >
      <div>
        <p className="text-xs font-medium uppercase tracking-wide text-text-muted">
          Status message
        </p>
        <div className="mt-2" aria-live="polite">
          {ticket.message ? (
            <p className="case-outcome-enter text-xl font-medium leading-snug text-ink sm:text-2xl">
              {ticket.message}
            </p>
          ) : (
            <p className="rounded-md border border-warn/30 bg-warn-soft px-3 py-3 text-sm text-warn">
              {hint === 'reserved'
                ? 'Payment processing — not confirmed yet.'
                : hint === 'starting'
                  ? 'Case opened — waiting for the workflow to update this message.'
                  : 'Waiting for a verified status message.'}
            </p>
          )}
        </div>
        {ticket.status === 'escalated' ? (
          <p className="mt-3 text-sm leading-relaxed text-text">{ESCALATION_WAIT_EXPLANATION}</p>
        ) : null}
        {mode !== 'stop' ? (
          <p className="mt-2 text-xs text-text-muted">
            {mode === 'slow'
              ? 'Checking again every 10 seconds…'
              : 'Checking for updates…'}
          </p>
        ) : null}
      </div>

      <div className="flex flex-wrap gap-2">
        <StatusBadge
          label={ticketStatusLabel(
            ticket.status,
            ticket.photographs?.length ?? 0,
            ticket.replacement_review_open === true,
          )}
        />
        {ticket.refund_status ? (
          <StatusBadge label={`Refund: ${ticket.refund_status}`} />
        ) : null}
        <StatusBadge label={categoryLabel(ticket.category)} />
      </div>

      {(ticket.updates ?? []).length > 0 ? (
        <div className="border-t border-line pt-4">
          <p className="text-xs font-medium uppercase tracking-wide text-text-muted">
            Specialist messages
          </p>
          <ul className="mt-3 flex flex-col gap-3">
            {(ticket.updates ?? []).map((update) => (
              <li key={update.id} className="rounded-md border border-line px-3 py-3">
                <p className="text-xs font-medium text-text-muted">
                  {update.kind === 'resolution_note'
                    ? 'Closing note'
                    : 'Message from a specialist'}
                </p>
                <p className="mt-1 text-sm leading-relaxed text-text">{update.body}</p>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {(ticket.review_notes ?? []).length > 0 ? (
        <div className="border-t border-line pt-4">
          <p className="text-xs font-medium uppercase tracking-wide text-text-muted">
            Replacement notes
          </p>
          <ul className="mt-3 flex flex-col gap-3">
            {(ticket.review_notes ?? []).map((note) => (
              <li key={note.id} className="rounded-md border border-line px-3 py-3">
                <p className="text-sm leading-relaxed text-text">{note.note}</p>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <PhotographPanel ticket={ticket} onUploaded={onUploaded} />

      <dl className="grid gap-3 border-t border-line pt-4 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-text-muted">Summary</dt>
          <dd className="mt-0.5 text-text">{ticket.summary}</dd>
        </div>
        <div>
          <dt className="text-text-muted">Product</dt>
          <dd className="mt-0.5 text-text">
            {productNamesText(ticket.product_names) ?? '—'}
          </dd>
        </div>
        <div>
          <dt className="text-text-muted">Order</dt>
          <dd className="mt-0.5 font-mono text-xs tabular-nums text-text">
            {ticket.order_id ? truncateId(ticket.order_id) : '—'}
          </dd>
        </div>
      </dl>
    </section>
  )
}

function PhotographPanel({
  ticket,
  onUploaded,
}: {
  ticket: Ticket
  onUploaded: () => void
}) {
  const photographs = ticket.photographs ?? []
  const [file, setFile] = useState<File | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (file === null || sending) return
    setSending(true)
    setError(null)
    try {
      await uploadPhotograph(ticket.id, file)
      setFile(null)
      if (fileInput.current) fileInput.current.value = ''
      onUploaded()
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.detail : 'Could not upload the photograph')
    } finally {
      setSending(false)
    }
  }

  if (ticket.photograph_deadline == null && photographs.length === 0 && !ticket.photograph_upload_open) {
    return null
  }

  return (
    <div className="border-t border-line pt-4">
      <p className="text-xs font-medium uppercase tracking-wide text-text-muted">
        Photographs
      </p>
      {ticket.photograph_deadline ? (
        <p className="mt-2 text-sm text-text">
          Photograph deadline (UTC): {formatUtc(ticket.photograph_deadline)}
        </p>
      ) : null}
      <p className="mt-1 text-sm text-text-muted">
        Photographs received: {photographs.length}
      </p>
      <AcceptedPhotographs ticketId={ticket.id} photographs={photographs} />
      {ticket.photograph_upload_open ? (
        <form className="mt-3 flex flex-col gap-3" onSubmit={onSubmit}>
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={sending}
              onClick={() => fileInput.current?.click()}
              className="min-h-10 rounded-md border border-line bg-paper px-3 py-2 text-sm font-medium text-text hover:border-accent disabled:opacity-60"
            >
              Choose photograph
            </button>
            {file ? <p className="text-sm text-text">{file.name}</p> : null}
          </div>
          <input
            ref={fileInput}
            id={`photo-${ticket.id}`}
            className="sr-only"
            type="file"
            accept="image/jpeg,image/png,image/webp"
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null)
            }}
          />
          {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}
          <button
            type="submit"
            disabled={file === null || sending}
            className="min-h-10 self-start rounded-md bg-accent px-3 py-2 text-sm font-medium text-text-on-ink hover:bg-accent-hover disabled:opacity-60"
          >
            {sending ? 'Uploading…' : 'Upload photograph'}
          </button>
        </form>
      ) : null}
    </div>
  )
}

function AcceptedPhotographs({
  ticketId,
  photographs,
}: {
  ticketId: string
  photographs: PhotographSummary[]
}) {
  const [urls, setUrls] = useState<{ id: string; url: string }[]>([])
  const ids = photographs.map((photograph) => photograph.id).join(',')

  useEffect(() => {
    if (photographs.length === 0) return
    let cancelled = false
    const created: string[] = []
    void (async () => {
      const next: { id: string; url: string }[] = []
      for (const photograph of photographs) {
        try {
          const blob = await fetchPhotograph(ticketId, photograph.id)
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
      setUrls(next)
    })()
    return () => {
      cancelled = true
      for (const url of created) URL.revokeObjectURL(url)
    }
  }, [ticketId, ids, photographs])

  if (urls.length === 0) return null
  return (
    <ul className="mt-3 flex flex-col gap-3">
      {urls.map((item) => (
        <li key={item.id}>
          <img
            src={item.url}
            alt="Accepted photograph"
            className="max-h-64 rounded-md border border-line"
          />
        </li>
      ))}
    </ul>
  )
}

function formatUtc(value: string): string {
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toISOString().replace('.000Z', 'Z')
}
