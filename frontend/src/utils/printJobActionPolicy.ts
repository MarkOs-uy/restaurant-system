import { PrintJobStatus } from "../types/printJob.ts"

import {
    PrintJobActionType,
    type SupportedPrintJobActionType,
    type PrintJobActionState,
} from "../types/printJobAction.ts"


const AVAILABLE_ACTIONS: Record<
    PrintJobStatus,
    readonly SupportedPrintJobActionType[]
> = {

    PENDING: [
        PrintJobActionType.DISCARD,
    ],

    PROCESSING: [],

    RETRY_WAIT: [
        PrintJobActionType.RETRY_NOW,
        PrintJobActionType.DISCARD,
    ],

    BLOCKED: [
        PrintJobActionType.UNBLOCK,
        PrintJobActionType.DISCARD,
    ],

    FAILED: [
        PrintJobActionType.RETRY_FAILED,
        PrintJobActionType.DISCARD,
    ],

    UNCERTAIN: [
        PrintJobActionType.CONFIRM_DELIVERY,
        PrintJobActionType.RETRY_UNCERTAIN,
        PrintJobActionType.DISCARD,
    ],

    SENT: [],

    DISCARDED: [],

    CONFIRMED: [],
}


export function getAvailablePrintJobActions(
    status: PrintJobStatus
): readonly SupportedPrintJobActionType[] {

    return AVAILABLE_ACTIONS[status]
}


export function isPrintJobActionAllowed(
    status: PrintJobStatus,
    action: SupportedPrintJobActionType
): boolean {

    return getAvailablePrintJobActions(status)
        .includes(action)
}


// -------------------------------------------------------
// Validación de datos externos.
// -------------------------------------------------------

function isRecord(
    value: unknown
): value is Record<string, unknown> {

    return (
        typeof value === "object" &&
        value !== null &&
        !Array.isArray(value)
    )
}


function isPrintJobStatus(
    value: unknown
): value is PrintJobStatus {

    return Object.values(PrintJobStatus)
        .some(status => status === value)
}


function isAwareDatetime(
    value: unknown
): value is string {

    return (
        typeof value === "string" &&
        /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
        Number.isFinite(Date.parse(value))
    )
}


// -------------------------------------------------------
// Validar el estado administrativo recibido del backend.
// -------------------------------------------------------

export function parsePrintJobActionState(
    value: unknown
): PrintJobActionState {

    if (!isRecord(value)) {
        throw new Error("Estado administrativo inválido.")
    }

    const status = value.expected_status
    const attempts = value.expected_attempts
    const startedAt = value.expected_started_at
    const lastActionId = value.expected_last_action_id

    if (
        !isPrintJobStatus(status) ||

        typeof attempts !== "number" ||
        !Number.isSafeInteger(attempts) ||
        attempts < 0 ||

        (
            startedAt !== null &&
            !isAwareDatetime(startedAt)
        ) ||

        (
            lastActionId !== null &&
            (
                typeof lastActionId !== "number" ||
                !Number.isSafeInteger(lastActionId) ||
                lastActionId <= 0
            )
        )
    ) {

        throw new Error("Estado administrativo inválido.")
    }

    return {

        expected_status: status,

        expected_attempts: attempts,

        expected_started_at: startedAt,

        expected_last_action_id: lastActionId,
    }
}