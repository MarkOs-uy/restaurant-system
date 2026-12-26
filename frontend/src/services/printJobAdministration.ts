import { jwtDecode } from "jwt-decode"

import { API_URL, apiFetch } from "../api"

import { readAuth } from "./auth"

import { UserRole } from "../types/userRole"

import { createOperationId } from "../utils/operationId"

import { getPrintJobActionState } from "./printJobActions"

import type {
    PrintJobActionState,
    PrintJobActionResponse,
} from "../types/printJobAction"

import {

    printJobActionScopeKey,

    createPrintJobActionOperation,

    executePrintJobActionOperation,

    listPrintJobActionOperations,

    PrintJobActionOperationChanged,

    type PrintJobActionIntent,

    type PrintJobActionScope,

    type PendingPrintJobAction,

} from "../utils/printJobActionOperations"


export type {
    PrintJobActionIntent,
    PendingPrintJobAction,
} from "../utils/printJobActionOperations"


export {

    PrintJobActionOperationChanged,

    isDefinitivePrintJobActionRejection,

} from "../utils/printJobActionOperations"


export const PRINT_JOB_ACTION_STORAGE_CHANGED =
    "marcha:print-job-action-storage-changed"


// -------------------------------------------------------
// Estado observado asociado al administrador que
// realizó la consulta.
// -------------------------------------------------------

export interface PrintJobActionObservation {

    readonly jobId: number

    readonly scopeKey: string

    readonly state: Readonly<PrintJobActionState>
}


// -------------------------------------------------------
// Contexto autenticado.
// -------------------------------------------------------

interface AuthorizedContext {

    scope: PrintJobActionScope

    token: string
}


// -------------------------------------------------------
// Operaciones en curso en esta instancia del frontend.
//
// Se bloquea por contexto de trabajo, no solamente UUID.
// -------------------------------------------------------

const inFlight = new Set<string>()


// -------------------------------------------------------
// Obtener y validar la identidad administrativa.
// -------------------------------------------------------

function getContext(jobId: number): AuthorizedContext {

    if (
        !Number.isSafeInteger(jobId) ||
        jobId <= 0
    ) {
        throw new Error(
            "Identificador de trabajo inválido."
        )
    }

    const auth = readAuth()

    if (
        !auth.token ||
        auth.role !== UserRole.ADMIN
    ) {
        throw new Error(
            "Se requiere una sesión de administrador."
        )
    }

    const payload = jwtDecode<{

        sub?: string

        restaurant_id?: number

        role?: string

    }>(auth.token)

    const actorId = Number(payload.sub)

    const restaurantId = payload.restaurant_id

    if (

        typeof payload.sub !== "string" ||

        !/^\d+$/.test(payload.sub) ||

        !Number.isSafeInteger(actorId) ||

        actorId <= 0 ||

        typeof restaurantId !== "number" ||

        !Number.isSafeInteger(restaurantId) ||

        restaurantId <= 0 ||

        restaurantId !== auth.restaurantId ||

        payload.role !== UserRole.ADMIN

    ) {

        throw new Error(
            "Identidad administrativa inválida."
        )
    }

    return {

        token: auth.token,

        scope: {

            api: API_URL,

            restaurantId,

            actorId,

            jobId,
        },
    }
}


// -------------------------------------------------------
// Notificar cambios al resto de componentes de la pestaña.
// -------------------------------------------------------

function notifyStorageChanged(): void {

    window.dispatchEvent(
        new Event(PRINT_JOB_ACTION_STORAGE_CHANGED)
    )
}


// -------------------------------------------------------
// Consultar estado observado.
//
// Conserva la identidad del administrador que lo solicitó.
// -------------------------------------------------------

export async function observePrintJobAction(

    jobId: number,

    signal?: AbortSignal

): Promise<PrintJobActionObservation> {

    const context = getContext(jobId)

    const scopeKey =
        printJobActionScopeKey(context.scope)

    const state = await getPrintJobActionState(

        jobId,

        signal,

        context.token
    )

    // No utilizar una observación obtenida bajo
    // un contexto de autenticación diferente.

    const current = getContext(jobId)

    if (
        printJobActionScopeKey(current.scope) !== scopeKey
    ) {

        throw new PrintJobActionOperationChanged()
    }

    return Object.freeze({

        jobId,

        scopeKey,

        state: Object.freeze({ ...state }),
    })
}


// -------------------------------------------------------
// Consultar operaciones pendientes e indicador de ejecución.
// -------------------------------------------------------

export function readPrintJobActionOperations(
    jobId: number
) {

    const { scope } = getContext(jobId)

    const scopeKey =
        printJobActionScopeKey(scope)

    return {

        operations: listPrintJobActionOperations(
            localStorage,
            scope
        ),

        inFlight: inFlight.has(scopeKey),
    }
}


// -------------------------------------------------------
// Persistir una nueva intención administrativa confirmada.
//
// Todavía no envía ninguna petición.
// -------------------------------------------------------

export function beginPrintJobAction(

    observation: PrintJobActionObservation,

    intent: PrintJobActionIntent

): PendingPrintJobAction {

    const { scope } = getContext(
        observation.jobId
    )

    const scopeKey =
        printJobActionScopeKey(scope)

    if (
        observation.scopeKey !== scopeKey
    ) {
        throw new PrintJobActionOperationChanged()
    }

    if (inFlight.has(scopeKey)) {

        throw new Error(
            "Ya existe una operación administrativa en curso."
        )
    }

    const operation = createPrintJobActionOperation(

        localStorage,

        scope,

        {
            ...intent,
            state: { ...observation.state },
        },

        createOperationId
    )

    notifyStorageChanged()

    return operation
}


// -------------------------------------------------------
// Ejecutar o recuperar una operación persistida.
//
// No genera un UUID nuevo.
// No consulta un estado actualizado.
// No altera el cuerpo original.
// -------------------------------------------------------

export async function confirmStoredPrintJobAction(

    operation: PendingPrintJobAction

): Promise<PrintJobActionResponse> {

    const context = getContext(operation.jobId)

    const scopeKey =
        printJobActionScopeKey(context.scope)

    if (operation.scope !== scopeKey) {

        throw new PrintJobActionOperationChanged()
    }

    if (inFlight.has(scopeKey)) {

        throw new Error(
            "Ya existe una operación administrativa en curso."
        )
    }

    inFlight.add(scopeKey)

    try {

        notifyStorageChanged()

        return await executePrintJobActionOperation(

            localStorage,

            context.scope,

            operation,

            (path, body) =>

                apiFetch<unknown>(path, {

                    method: "POST",

                    body,

                    suppressErrorToast: true,

                    headers: {

                        Authorization:
                            `Bearer ${context.token}`,
                    },
                })
        )

    } finally {

        inFlight.delete(scopeKey)

        notifyStorageChanged()
    }
}