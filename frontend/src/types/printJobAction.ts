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