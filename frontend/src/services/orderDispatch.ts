import { API_URL, apiFetch } from "../api"

import {
    createOperationId,
} from "../utils/operationId"


// -------------------------------------------------------
// Identificación de la operación pendiente
// -------------------------------------------------------

function storageKey(orderId: number): string {

    return (
        `marcha:order-dispatch:v1:${API_URL}:${orderId}`
    )
}


// -------------------------------------------------------
// Recuperar una operación no resuelta
// -------------------------------------------------------

export function getPendingDispatchOperation(
    orderId: number
): string | null {

    return localStorage.getItem(
        storageKey(orderId)
    )
}


// -------------------------------------------------------
// Recuperar o generar el UUID de la operación
// -------------------------------------------------------

function getOrCreateOperation(
    orderId: number
): string {

    const existing = getPendingDispatchOperation(
        orderId
    )

    if (existing !== null) {

        return existing
    }

    const operationId = createOperationId()

    localStorage.setItem(
        storageKey(orderId),
        operationId
    )

    return operationId
}


// -------------------------------------------------------
// Finalizar únicamente la operación correspondiente
// -------------------------------------------------------

function clearOperation(
    orderId: number,
    operationId: string
): void {

    const key = storageKey(orderId)

    if (localStorage.getItem(key) === operationId) {

        localStorage.removeItem(key)
    }
}


// -------------------------------------------------------
// Validar respuesta mínima del servidor
// -------------------------------------------------------

function isOrderResponse(
    value: unknown,
    orderId: number
): boolean {

    if (
        typeof value !== "object" ||
        value === null
    ) {

        return false
    }

    const data = value as Record<string, unknown>

    return (
        data.id === orderId &&

        typeof data.status === "string" &&

        Array.isArray(data.items)
    )
}


// -------------------------------------------------------
// Ejecutar o reintentar el despacho
// -------------------------------------------------------

export async function dispatchOrder(
    orderId: number
): Promise<void> {

    if (
        !Number.isSafeInteger(orderId) ||
        orderId <= 0
    ) {

        throw new Error("Identificador de orden inválido")
    }

    const operationId = getOrCreateOperation(
        orderId
    )

    try {

        const response = await apiFetch<unknown>(
            `/orders/${orderId}/send-to-kitchen`,

            {
                method: "POST",

                body: {
                    operation_id: operationId,
                },

                suppressErrorToast: true,
            }
        )

        if (!isOrderResponse(response, orderId)) {

            throw new Error(
                "No se pudo verificar la respuesta del despacho"
            )
        }

        // Tenemos una respuesta válida:
        // el despacho fue realizado o reconocido.

        clearOperation(
            orderId,
            operationId
        )

    } catch (error: unknown) {

        if (
            typeof error === "object" &&
            error !== null
        ) {

            const data = error as Record<string, unknown>

            // Rechazos definitivos que demuestran que el
            // servidor no reconoció un despacho existente.

            if (
                data.status === 409 &&

                (
                    data.code === "not_pending_items_to_send" ||

                    data.code === "order_already_closed" ||

                    data.code === "order_already_cancelled"
                )
            ) {

                clearOperation(
                    orderId,
                    operationId
                )
            }
        }

        // Ante cualquier otro error, conservamos el UUID.

        throw error
    }
}