export const PrintJobStatus = {
  PENDING: "PENDING",
  PROCESSING: "PROCESSING",
  RETRY_WAIT: "RETRY_WAIT",
  SENT: "SENT",
  FAILED: "FAILED",
  UNCERTAIN: "UNCERTAIN",
  BLOCKED: "BLOCKED",
  DISCARDED: "DISCARDED",
  CONFIRMED: "CONFIRMED"
} as const

export type PrintJobStatus =
  typeof PrintJobStatus[keyof typeof PrintJobStatus]


export const KitchenTicketType = {
  NEW_ORDER: "NEW_ORDER",
  ADDITION: "ADDITION",
  CANCELLATION: "CANCELLATION"
} as const

export type KitchenTicketType =
  typeof KitchenTicketType[keyof typeof KitchenTicketType]


export interface PrintJobResponse {
  id: number
  restaurant_id: number

  printer_id: number
  station_id: number
  order_id: number

  operation_id: string
  requested_by_id: number

  ticket_type: KitchenTicketType
  status: PrintJobStatus

  attempts: number
  max_attempts: number
  retry_cycle_start_attempt: number

  authorized_resend: boolean

  next_attempt_at: string
  created_at: string

  started_at: string | null
  sent_at: string | null
  finished_at: string | null

  last_error_code: string | null
  last_error: string | null

  reprint_of_id: number | null
}


export interface PrintJobFilters {
  status?: PrintJobStatus
  printer_id?: number
  station_id?: number
  order_id?: number
}


export interface PrintJobPage {
  jobs: PrintJobResponse[]
  hasNext: boolean
}