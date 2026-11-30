import { useEffect, useRef, useState, type MutableRefObject } from 'react'
import { Link, useParams } from 'react-router-dom'

import { ApiError } from '../api'
import {
  getEscalation,
  replyToEscalation,
  resolveEscalation,
  type Escalation,
} from '../api/escalations'
import { categoryLabel } from '../api/tickets'
import { productNamesText } from '../lib/productLabel'

/**
 * One escalated ticket. A reply is customer-visible text.
 * It does not approve a refund or a replacement.
 */
export function EscalationDetailPage() {
  const { ticketId } = useParams()
  const [row, setRow] = useState<Escalation | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reply, setReply] = useState('')
  const [note, setNote] = useState('')
  const [sending, setSending] = useState(false)
  const replyKey = useRef<string | null>(null)
  const replyText = useRef('')
  const noteKey = useRef<string | null>(null)
  const noteText = useRef('')

  useEffect(() => {
    if (!ticketId) return
    let cancelled = false
    setRow(null)
    setError(null)
    getEscalation(ticketId)
      .then((escalation) => {
        if (!cancelled) setRow(escalation)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setRow(null)
        setError(err instanceof ApiError ? err.detail : 'Could not load this case')
      })
    return () => {
      cancelled = true
    }
  }, [ticketId])

  const product = row ? productNamesText(row.product_names) : null
  const waiting = row?.status === 'escalated'
  const busy = sending

  async function submit(
    action: 'reply' | 'resolve',
    text: string,
    keyRef: MutableRefObject<string | null>,
    textRef: MutableRefObject<string>,
  ) {
    if (!ticketId || busy) return
    const trimmed = text.trim()
    if (!trimmed) {
      setError('Write a message')
      return
    }
    if (textRef.current !== trimmed || keyRef.current === null) {
      keyRef.current = crypto.randomUUID()
      textRef.current = trimmed
    }
    setSending(true)
    setError(null)
    try {
      const next =
        action === 'reply'
          ? await replyToEscalation(ticketId, {
              body: trimmed,
              idempotency_key: keyRef.current,
            })
          : await resolveEscalation(ticketId, {
              note: trimmed,
              idempotency_key: keyRef.current,
            })
      setRow(next)
      if (action === 'reply') setReply('')
      else setNote('')
      keyRef.current = null
      textRef.current = ''
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.detail : 'Could not save this message')
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <p>
        <Link to="/review/escalations" className="text-sm font-medium text-accent hover:underline">
          Back to escalations
        </Link>
      </p>

      <header>
        <h1 className="font-brand text-2xl font-semibold text-ink">{product ?? 'Escalated case'}</h1>
        <p className="mt-1 text-sm text-text-muted">
          This case is not a refund proposal. A message here does not approve a refund or a
          replacement.
        </p>
      </header>

      {error ? (
        <p
          role="alert"
          className="rounded-md border border-danger/20 bg-danger-soft px-3 py-2 text-sm text-danger"
        >
          {error}
        </p>
      ) : null}

      {row === null && error === null ? (
        <p className="text-sm text-text-muted" aria-live="polite">
          Loading case…
        </p>
      ) : null}

      {row ? (
        <div className="flex flex-col gap-6">
          <dl className="grid gap-4 text-sm">
            <div>
              <dt className="text-text-muted">Category</dt>
              <dd className="mt-1 text-text">{categoryLabel(row.category)}</dd>
            </div>
            <div>
              <dt className="text-text-muted">Product</dt>
              <dd className="mt-1 text-text">{product ?? '—'}</dd>
            </div>
            <div>
              <dt className="text-text-muted">Status message</dt>
              <dd className="mt-1 text-text">{row.resolution_message ?? 'No stored message.'}</dd>
            </div>
            <div>
              <dt className="text-text-muted">Customer description. This is not refund evidence.</dt>
              <dd className="mt-1 whitespace-pre-wrap text-text">{row.summary}</dd>
            </div>
          </dl>

          {row.messages.length > 0 ? (
            <section className="flex flex-col gap-3">
              <h2 className="text-sm font-medium text-ink">Messages to the customer</h2>
              <ul className="flex flex-col gap-3">
                {row.messages.map((message) => (
                  <li key={message.id} className="rounded-md border border-line px-3 py-3">
                    <p className="text-xs font-medium text-text-muted">
                      {message.kind === 'resolution_note' ? 'Closing note' : 'Reply'}
                    </p>
                    <p className="mt-1 text-sm leading-relaxed text-text">{message.body}</p>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {waiting ? (
            <form
              className="flex flex-col gap-4 border-t border-line pt-4"
              onSubmit={(event) => {
                event.preventDefault()
              }}
            >
              <div className="flex flex-col gap-1.5">
                <label htmlFor="specialist-reply" className="text-sm font-medium text-text">
                  Reply to the customer
                </label>
                <textarea
                  id="specialist-reply"
                  name="reply"
                  value={reply}
                  maxLength={2000}
                  disabled={busy}
                  onChange={(event) => setReply(event.target.value)}
                  className="min-h-24 rounded-md border border-line bg-paper px-3 py-2.5 text-sm text-text outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lamp disabled:opacity-60"
                />
                <button
                  type="button"
                  disabled={busy || reply.trim() === ''}
                  onClick={() => void submit('reply', reply, replyKey, replyText)}
                  className="min-h-10 self-start rounded-md bg-accent px-3 py-2 text-sm font-medium text-text-on-ink hover:bg-accent-hover disabled:opacity-60"
                >
                  {busy ? 'Sending…' : 'Send reply'}
                </button>
              </div>

              <div className="flex flex-col gap-1.5">
                <label htmlFor="specialist-note" className="text-sm font-medium text-text">
                  Closing note
                </label>
                <textarea
                  id="specialist-note"
                  name="note"
                  value={note}
                  maxLength={2000}
                  disabled={busy}
                  onChange={(event) => setNote(event.target.value)}
                  className="min-h-24 rounded-md border border-line bg-paper px-3 py-2.5 text-sm text-text outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lamp disabled:opacity-60"
                />
                <p className="text-xs leading-relaxed text-text-muted">
                  Marking this reviewed tells the customer that this review did not approve a
                  refund or a replacement. The closing note is shown with that sentence.
                </p>
                <button
                  type="button"
                  disabled={busy || note.trim() === ''}
                  onClick={() => void submit('resolve', note, noteKey, noteText)}
                  className="min-h-10 self-start rounded-md border border-line bg-paper px-3 py-2 text-sm font-medium text-text hover:border-accent disabled:opacity-60"
                >
                  {busy ? 'Sending…' : 'Mark reviewed'}
                </button>
              </div>
            </form>
          ) : (
            <p className="text-sm text-text-muted">This case has left the escalation inbox.</p>
          )}
        </div>
      ) : null}
    </div>
  )
}
