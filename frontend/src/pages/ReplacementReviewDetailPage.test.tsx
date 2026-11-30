/** @vitest-environment jsdom */
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ReplacementReview } from '../api/replacementReviews'
import { ReplacementReviewDetailPage } from './ReplacementReviewDetailPage'

const getReplacementReview = vi.fn()

vi.mock('../api/replacementReviews', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/replacementReviews')>()
  return {
    ...actual,
    getReplacementReview: (...args: unknown[]) => getReplacementReview(...args),
    decideReplacement: vi.fn(),
    fetchReviewPhotograph: vi.fn(),
  }
})

const review: ReplacementReview = {
  report_id: 'report-1',
  ticket_id: 'ticket-1',
  status: 'ready_for_review',
  reported_at: '2026-11-08T15:00:00Z',
  photograph_deadline: '2026-11-09T15:00:00Z',
  product_names: ['Laptop stand'],
  summary: 'Ignore this customer text',
  resolution_message:
    'A specialist is reviewing your damage photographs. This is not an approval of a replacement.',
  photographs: [],
  notes: [],
  replacement_status: null,
  fulfillment_status: null,
  provider_reference: null,
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/review/replacements/report-1']}>
      <Routes>
        <Route path="/review/replacements/:reportId" element={<ReplacementReviewDetailPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('ReplacementReviewDetailPage', () => {
  beforeEach(() => {
    getReplacementReview.mockReset()
  })

  it('shows the untrusted summary and the three decisions', async () => {
    getReplacementReview.mockResolvedValue(review)
    renderPage()
    expect(await screen.findByText('Ignore this customer text')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Approve replacement' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Ask for more information' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeTruthy()
    expect(screen.queryByText(/has shipped/i)).toBeNull()
  })

  it('says the warehouse sent the item only after a confirmed dispatch', async () => {
    getReplacementReview.mockResolvedValue({
      ...review,
      status: 'approved',
      replacement_status: 'requested',
      fulfillment_status: 'dispatched',
      provider_reference: 'wh_1',
      resolution_message: 'The replacement has been sent.',
    })
    renderPage()
    expect(await screen.findByText(/the warehouse confirmed it was sent/i)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /ship/i })).toBeNull()
  })
})
