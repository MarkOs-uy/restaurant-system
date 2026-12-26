import {
    PrintJobActionType,
    type SupportedPrintJobActionType,
    type PrintJobActionState,
    type PrintJobActionRequest,
    type PrintJobUnblockRequest,
    type PrintJobRetryRequest,
    type PrintJobRetryUncertainRequest,
    type PrintJobActionResponse
} from "../types/printJobAction.ts"

import {
    parsePrintJobActionState,
    isPrintJobActionAllowed,
} from "./printJobActionPolicy.ts"


// -------------------------------------------------------
// Identidad del contexto administrativo.
// -------------------------------------------------------

export interface PrintJobActionScope {

    api: string
    restaurantId: number
    actorId: number
    jobId: number
}


// -------------------------------------------------------
// Acciones que no requieren parámetros adicionales.
// -------------------------------------------------------

type BasicActionType =
    | typeof PrintJobActionType.DISCARD
    | typeof PrintJobActionType.RETRY_NOW
    | typeof PrintJobActionType.CONFIRM_DELIVERY


// -------------------------------------------------------
// Borrador confirmado por el administrador.
// -------------------------------------------------------

export type PrintJobActionIntent = {

    reason: string

} & (

    | {
        actionType: BasicActionType
    }

    | {
        actionType: typeof PrintJobActionType.UNBLOCK
        additionalAttempts: number | null
    }

    | {
        actionType: typeof PrintJobActionType.RETRY_FAILED
        additionalAttempts: number
    }

    | {
        actionType: typeof PrintJobActionType.RETRY_UNCERTAIN
        additionalAttempts: number
        duplicateRiskAcknowledged: true
    }
)


export type PrintJobActionDraft = PrintJobActionIntent & {

    state: PrintJobActionState
}


// -------------------------------------------------------
// Operación persistida.
//
// El tipo de acción determina la estructura de request.
// -------------------------------------------------------

export type PendingPrintJobAction = {

    scope: string
    jobId: number

} & (

    | {
        actionType: BasicActionType
        request: PrintJobActionRequest
    }

    | {
        actionType: typeof PrintJobActionType.UNBLOCK
        request: PrintJobUnblockRequest
    }

    | {
        actionType: typeof PrintJobActionType.RETRY_FAILED
        request: PrintJobRetryRequest
    }

    | {
        actionType: typeof PrintJobActionType.RETRY_UNCERTAIN
        request: PrintJobRetryUncertainRequest
    }
)


type StorageLike = Pick<
    Storage,
    "getItem" | "setItem" | "removeItem" | "key" | "length"
>


const UUID =
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i


function positive(value: unknown): value is number {

    return (
        typeof value === "number" &&
        Number.isSafeInteger(value) &&
        value > 0
    )
}


function isRecord(
    value: unknown
): value is Record<string, unknown> {

    return (
        typeof value === "object" &&
        value !== null &&
        !Array.isArray(value)
    )
}


function validReason(value: unknown): value is string {

    return (
        typeof value === "string" &&
        value.trim() === value &&
        value.length > 0 &&
        Array.from(value).length <= 1000
    )
}


function validAdditionalAttempts(
    value: unknown
): value is number {

    return positive(value) && value <= 20
}


function isSupportedAction(
    value: unknown
): value is SupportedPrintJobActionType {

    return (
        value !== PrintJobActionType.REPRINT &&
        Object.values(PrintJobActionType)
            .some(action => action === value)
    )
}


// -------------------------------------------------------
// Clave de contexto independiente por actor, restaurante,
// API y trabajo de impresión.
// -------------------------------------------------------

export function printJobActionScopeKey(
    scope: PrintJobActionScope
): string {

    if (
        typeof scope.api !== "string" ||
        !scope.api.trim() ||
        !positive(scope.restaurantId) ||
        !positive(scope.actorId) ||
        !positive(scope.jobId)
    ) {
        throw new Error(
            "Identidad administrativa inválida."
        )
    }

    return "marcha:print-job-action:v1:" +

        encodeURIComponent(JSON.stringify([
            scope.api,
            scope.restaurantId,
            scope.actorId,
            scope.jobId,
        ])) + ":"
}


// -------------------------------------------------------
// Validación de los campos exactos de cada solicitud.
// -------------------------------------------------------

const BASE_REQUEST_FIELDS = [

    "operation_id",
    "reason",

    "expected_status",
    "expected_attempts",
    "expected_started_at",
    "expected_last_action_id",
]


function ensureRequestFields(
    request: Record<string, unknown>,
    additionalFields: string[] = []
): void {

    const expected = [
        ...BASE_REQUEST_FIELDS,
        ...additionalFields,
    ]

    const actual = Object.keys(request)

    if (
        actual.length !== expected.length ||
        !expected.every(field =>
            Object.prototype.hasOwnProperty.call(
                request,
                field
            )
        )
    ) {
        throw new Error(
            "Campos de la operación administrativa inválidos."
        )
    }
}


// -------------------------------------------------------
// Interpretar y validar una operación almacenada.
// -------------------------------------------------------

function parseOperation(
    raw: string,
    prefix: string,
    key: string,
    jobId: number
): PendingPrintJobAction {

    const value: unknown = JSON.parse(raw)

    if (
        !isRecord(value) ||
        value.scope !== prefix ||
        value.jobId !== jobId ||
        !isSupportedAction(value.actionType) ||
        !isRecord(value.request)
    ) {
        throw new Error(
            "Registro administrativo pendiente inválido."
        )
    }

    const actionType = value.actionType
    const request = value.request

    const operationId = request.operation_id
    const reason = request.reason

    if (
        typeof operationId !== "string" ||
        !UUID.test(operationId) ||
        key !== prefix + operationId ||
        !validReason(reason)
    ) {
        throw new Error(
            "Identidad o motivo de la operación inválidos."
        )
    }

    const state = parsePrintJobActionState(request)

    if (
        !isPrintJobActionAllowed(
            state.expected_status,
            actionType
        )
    ) {
        throw new Error(
            "Acción incompatible con el estado observado."
        )
    }

    const common = {

        scope: prefix,

        jobId,
    }

    const commonRequest = {

        operation_id: operationId,

        reason,

        ...state,
    }

    switch (actionType) {

        case PrintJobActionType.DISCARD:
        case PrintJobActionType.RETRY_NOW:
        case PrintJobActionType.CONFIRM_DELIVERY:

            ensureRequestFields(request)

            return {
                ...common,
                actionType,
                request: commonRequest,
            }


        case PrintJobActionType.UNBLOCK: {

            ensureRequestFields(
                request,
                ["additional_attempts"]
            )

            const attempts = request.additional_attempts

            if (
                attempts !== null &&
                !validAdditionalAttempts(attempts)
            ) {
                throw new Error(
                    "Presupuesto de intentos inválido."
                )
            }

            return {
                ...common,
                actionType,
                request: {
                    ...commonRequest,
                    additional_attempts: attempts,
                },
            }
        }


        case PrintJobActionType.RETRY_FAILED: {

            ensureRequestFields(
                request,
                ["additional_attempts"]
            )

            const attempts = request.additional_attempts

            if (!validAdditionalAttempts(attempts)) {
                throw new Error(
                    "Presupuesto de intentos inválido."
                )
            }

            return {
                ...common,
                actionType,
                request: {
                    ...commonRequest,
                    additional_attempts: attempts,
                },
            }
        }


        case PrintJobActionType.RETRY_UNCERTAIN: {

            ensureRequestFields(request, [
                "additional_attempts",
                "duplicate_risk_acknowledged",
            ])

            const attempts = request.additional_attempts

            if (
                !validAdditionalAttempts(attempts) ||
                request.duplicate_risk_acknowledged !== true
            ) {
                throw new Error(
                    "Autorización de reenvío inválida."
                )
            }

            return {
                ...common,
                actionType,
                request: {
                    ...commonRequest,
                    additional_attempts: attempts,
                    duplicate_risk_acknowledged: true,
                },
            }
        }
    }
}


// -------------------------------------------------------
// Recuperar operaciones pendientes del contexto actual.
// -------------------------------------------------------

export function listPrintJobActionOperations(
    storage: StorageLike,
    scope: PrintJobActionScope
): PendingPrintJobAction[] {

    const prefix = printJobActionScopeKey(scope)

    const keys = new Set<string>()

    for (let index = 0; index < storage.length; index++) {

        const key = storage.key(index)

        if (key?.startsWith(prefix)) {
            keys.add(key)
        }
    }

    const operations: PendingPrintJobAction[] = []

    for (const key of keys) {

        const raw = storage.getItem(key)

        if (raw !== null) {

            operations.push(
                parseOperation(
                    raw,
                    prefix,
                    key,
                    scope.jobId
                )
            )
        }
    }

    return operations.sort((a, b) =>
        a.request.operation_id.localeCompare(
            b.request.operation_id
        )
    )
}


// -------------------------------------------------------
// Crear y persistir una nueva operación administrativa.
//
// Todavía no realiza ninguna petición HTTP.
// -------------------------------------------------------

export function createPrintJobActionOperation(
    storage: StorageLike,
    scope: PrintJobActionScope,
    draft: PrintJobActionDraft,
    createId: () => string
): PendingPrintJobAction {

    const prefix = printJobActionScopeKey(scope)

    if (
        listPrintJobActionOperations(
            storage,
            scope
        ).length !== 0
    ) {
        throw new Error(
            "Ya existe una operación administrativa sin resolver."
        )
    }

    const operationId = createId()

    const state = parsePrintJobActionState(draft.state)

    const request = {

        operation_id: operationId,

        reason: draft.reason.trim(),

        ...state,

        ...("additionalAttempts" in draft
            ? {
                additional_attempts:
                    draft.additionalAttempts,
            }
            : {}),

        ...("duplicateRiskAcknowledged" in draft
            ? {
                duplicate_risk_acknowledged:
                    draft.duplicateRiskAcknowledged,
            }
            : {}),
    }

    const key = prefix + operationId

    const candidate = {

        scope: prefix,

        jobId: scope.jobId,

        actionType: draft.actionType,

        request,
    }

    const operation = parseOperation(
        JSON.stringify(candidate),
        prefix,
        key,
        scope.jobId
    )

    if (storage.getItem(key) !== null) {
        throw new Error("UUID administrativo ya existente.")
    }

    const serialized = JSON.stringify(operation)

    storage.setItem(key, serialized)

    if (storage.getItem(key) !== serialized) {
        throw new Error(
            "No se pudo conservar la operación administrativa."
        )
    }

    return operation
}

// -------------------------------------------------------
// 
// Identificar el endpoint y el estado resultante
// 
// -------------------------------------------------------

const ACTION_ENDPOINTS: Record<
    SupportedPrintJobActionType,
    string
> = {

    DISCARD: "discard",

    RETRY_NOW: "retry-now",

    UNBLOCK: "unblock",

    RETRY_FAILED: "retry-failed",

    CONFIRM_DELIVERY: "confirm-delivery",

    RETRY_UNCERTAIN: "retry-uncertain",
}


const RESULTING_STATUSES = {

    DISCARD: "DISCARDED",

    RETRY_NOW: "RETRY_WAIT",

    UNBLOCK: "PENDING",

    RETRY_FAILED: "PENDING",

    CONFIRM_DELIVERY: "CONFIRMED",

    RETRY_UNCERTAIN: "PENDING",

} as const satisfies Record<
    SupportedPrintJobActionType,
    string
>

// -------------------------------------------------------
// 
// Comparación de timestamps con microsegundos
// 
// -------------------------------------------------------
function timestampKey(
    value: string | null
): string | null {

    if (value === null) {
        return null
    }

    const match =
        /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:\d{2})$/
            .exec(value)

    if (!match) {
        throw new Error("Timestamp administrativo inválido.")
    }

    const seconds = Date.parse(
        match[1] + match[3]
    )

    if (!Number.isFinite(seconds)) {
        throw new Error("Timestamp administrativo inválido.")
    }

    const microseconds =
        (match[2] ?? "").padEnd(6, "0")

    return `${seconds}:${microseconds}`
}


function sameAuditedRequest(
    original: PendingPrintJobAction["request"],
    audited: PendingPrintJobAction["request"]
): boolean {

    return (

        timestampKey(original.expected_started_at) ===
        timestampKey(audited.expected_started_at)

        &&

        JSON.stringify({
            ...original,
            expected_started_at: null,
        }) ===

        JSON.stringify({
            ...audited,
            expected_started_at: null,
        })
    )
}

// -------------------------------------------------------
// 
// Verificación de la respuesta administrativa
// 
// -------------------------------------------------------
function isConfirmedAction(
    value: unknown,
    scope: PrintJobActionScope,
    operation: PendingPrintJobAction
): value is PrintJobActionResponse {

    if (!isRecord(value)) {
        return false
    }

    const request = operation.request

    const previousMax = value.previous_max_attempts

    if (
        !positive(value.id) ||

        value.restaurant_id !== scope.restaurantId ||

        value.actor_id !== scope.actorId ||

        value.print_job_id !== scope.jobId ||

        value.operation_id !== request.operation_id ||

        value.action_type !== operation.actionType ||

        value.reason !== request.reason ||

        value.previous_status !== request.expected_status ||

        value.previous_attempts !== request.expected_attempts ||

        value.resulting_attempts !== request.expected_attempts ||

        value.resulting_status !==
            RESULTING_STATUSES[operation.actionType] ||

        !positive(previousMax) ||

        !positive(value.resulting_max_attempts) ||

        value.related_job_id !== null ||

        typeof value.created_at !== "string" ||

        !Number.isFinite(Date.parse(value.created_at))
    ) {
        return false
    }

    const additionalAttempts =
        "additional_attempts" in request
            ? request.additional_attempts
            : null

    const expectedMax = additionalAttempts === null

        ? previousMax

        : request.expected_attempts + additionalAttempts

    if (value.resulting_max_attempts !== expectedMax) {

        return false
    }

    const details = value.details

    if (
        !isRecord(details) ||
        details.schema_version !== 1
    ) {
        return false
    }

    try {

        const auditedOperation = parseOperation(

            JSON.stringify({
                scope: operation.scope,
                jobId: operation.jobId,
                actionType: operation.actionType,
                request: details.request,
            }),

            operation.scope,

            operation.scope + request.operation_id,

            operation.jobId
        )

        return sameAuditedRequest(
            request,
            auditedOperation.request
        )

    } catch {

        return false
    }
}

// -------------------------------------------------------
// 
// Clasificación de los rechazos definitivos
// 
// -------------------------------------------------------
export function isDefinitivePrintJobActionRejection(
    error: unknown
): boolean {

    if (
        !isRecord(error) ||
        (
            error.status !== 400 &&
            error.status !== 404 &&
            error.status !== 409
        )
    ) {
        return false
    }

    return (

        typeof error.code === "string" &&

        [

            "print_job_not_found",

            "printer_not_found",

            "printer_inactive",

            "print_job_invalid_status",

            "print_job_invalid_payload",

            "print_job_attempts_exhausted",

            "print_job_attempts_limit_exceeded",

            "print_job_duplicate_risk_not_acknowledged",

            "print_job_action_state_conflict",

        ].includes(error.code)
    )
}

export class PrintJobActionOperationChanged extends Error {

    constructor() {

        super(
            "La operación administrativa pendiente cambió. Actualiza el trabajo."
        )

        this.name = "PrintJobActionOperationChanged"
    }
}


type SendPrintJobAction = (

    path: string,

    body: PendingPrintJobAction["request"]

) => Promise<unknown>


export async function executePrintJobActionOperation(

    storage: StorageLike,

    scope: PrintJobActionScope,

    operation: PendingPrintJobAction,

    send: SendPrintJobAction

): Promise<PrintJobActionResponse> {

    const prefix = printJobActionScopeKey(scope)

    if (
        operation.scope !== prefix ||
        operation.jobId !== scope.jobId
    ) {
        throw new PrintJobActionOperationChanged()
    }

    const key =
        prefix + operation.request.operation_id

    const raw = storage.getItem(key)

    if (raw === null) {
        throw new PrintJobActionOperationChanged()
    }

    const stored = parseOperation(
        raw,
        prefix,
        key,
        scope.jobId
    )

    let candidate: PendingPrintJobAction

    try {

        candidate = parseOperation(

            JSON.stringify(operation),

            prefix,

            key,

            scope.jobId
        )

    } catch {

        throw new PrintJobActionOperationChanged()
    }

    if (
        JSON.stringify(stored) !==
        JSON.stringify(candidate)
    ) {
        throw new PrintJobActionOperationChanged()
    }


    // ---------------------------------------------------
    // Eliminar únicamente nuestro registro original.
    // ---------------------------------------------------

    const clear = () => {

        if (storage.getItem(key) === raw) {

            storage.removeItem(key)

            if (storage.getItem(key) === raw) {

                throw new Error(
                    "No se pudo retirar la operación administrativa resuelta."
                )
            }
        }
    }


    // ---------------------------------------------------
    // Ejecutar utilizando la identidad y el estado original.
    // ---------------------------------------------------

    const path =
        `/print-jobs/${stored.jobId}/` +
        ACTION_ENDPOINTS[stored.actionType]

    let response: unknown

    try {

        response = await send(
            path,
            { ...stored.request }
        )

    } catch (error: unknown) {

        if (
            isDefinitivePrintJobActionRejection(error)
        ) {
            clear()
        }

        throw error
    }


    // ---------------------------------------------------
    // Verificar auditoría antes de eliminar la operación.
    // ---------------------------------------------------

    if (
        !isConfirmedAction(
            response,
            scope,
            stored
        )
    ) {
        throw new Error(
            "Respuesta administrativa no verificable."
        )
    }

    clear()

    return response
}