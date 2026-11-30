export { apiFetch, type ApiFetchOptions } from './client'
export {
  getEscalation,
  listEscalations,
  replyToEscalation,
  resolveEscalation,
  type Escalation,
} from './escalations'
export { ApiError, formatApiDetail } from './errors'
export { getOrder, listOrders, truncateId, type Order } from './orders'
export {
  DECISION_ALREADY_RECORDED,
  DECISION_RECORDED_ENQUEUE_FAILED,
  PROPOSAL_NOT_PENDING,
  decideProposal,
  getProposal,
  listProposals,
  type CustomerContext,
  type ProposalDecision,
  type ProposalDecisionResponse,
  type ProposalEvidence,
  type ProposalReview,
} from './proposals'
export {
  createRun,
  type Run,
  type RunCreate,
} from './runs'
export {
  TICKET_CATEGORIES,
  ESCALATION_WAIT_EXPLANATION,
  categoryLabel,
  createTicket,
  getTicket,
  listTickets,
  ticketStatusLabel,
  type Ticket,
  type TicketUpdate,
  type TicketCategory,
  type TicketCreate,
} from './tickets'
export {
  ACCESS_TOKEN_KEY,
  clearAccessToken,
  getAccessToken,
  setAccessToken,
} from './token'
