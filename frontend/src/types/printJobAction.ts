import type { PrintJobStatus } from "./printJob"


export const PrintJobActionType = {
    DISCARD: "DISCARD",
    RETRY_NOW: "RETRY_NOW",
    UNBLOCK: "UNBLOCK",
    RETRY_FAILED: "RETRY_FAILED",
    CONFIRM_DELIVERY: "CONFIRM_DELIVERY",
    RETRY_UNCERTAIN: "RETRY_UNCERTAIN",
    REPRINT: "REPRINT",
} as const


export type PrintJobActionType =
    typeof PrintJobActionType[keyof typeof PrintJobActionType]


export interface PrintJobActionResponse {

    id: number
    restaurant_id: number
    print_job_id: number
    actor_id: number

    operation_id: string

    action_type: PrintJobActionType

    previous_status: PrintJobStatus
    resulting_status: PrintJobStatus

    reason: string

    previous_attempts: number
    resulting_attempts: number

    previous_max_attempts: number
    resulting_max_attempts: number

    related_job_id: number | null

    details: Record<string, unknown>

    created_at: string
}


export interface PrintJobActionPage {

    actions: PrintJobActionResponse[]
    hasNext: boolean
}

// -------------------------------------------------------
// Acciones administrativas actualmente implementadas.
// -------------------------------------------------------

export type SupportedPrintJobActionType = Exclude<
    PrintJobActionType,
    typeof PrintJobActionType.REPRINT
>


// -------------------------------------------------------
// Estado observado para control de concurrencia.
// -------------------------------------------------------

export interface PrintJobActionState {

    expected_status: PrintJobStatus

    expected_attempts: number

    expected_started_at: string | null

    expected_last_action_id: number | null
}


// -------------------------------------------------------
// Solicitud administrativa común.
// -------------------------------------------------------

export interface PrintJobActionRequest
    extends PrintJobActionState {

    operation_id: string

    reason: string
}


// -------------------------------------------------------
// Desbloqueo.
// -------------------------------------------------------

export interface PrintJobUnblockRequest
    extends PrintJobActionRequest {

    additional_attempts: number | null
}


// -------------------------------------------------------
// Autorización de nuevo ciclo.
// -------------------------------------------------------

export interface PrintJobRetryRequest
    extends PrintJobActionRequest {

    additional_attempts: number
}


// -------------------------------------------------------
// Autorización explícita de reenvío incierto.
// -------------------------------------------------------

export interface PrintJobRetryUncertainRequest
    extends PrintJobRetryRequest {

    duplicate_risk_acknowledged: true
}