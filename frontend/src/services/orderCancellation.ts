// Adaptador de la persistencia de operaciones a la API y autenticación existentes.
import { jwtDecode } from "jwt-decode"
import { API_URL, apiFetch } from "../api"
import { readAuth } from "./auth"
import { UserRole } from "../types/userRole"
import { createOperationId } from "../utils/operationId"
import {
  createCancellationOperation,
  executeCancellationOperation,
  listCancellationOperations,
  type CancellationScope,
  type PendingCancellation
} from "../utils/cancellationOperations"

export type { PendingCancellation } from "../utils/cancellationOperations"
export { CancellationOperationChanged, isDefinitiveCancellationRejection } from "../utils/cancellationOperations"
export const CANCELLATION_STORAGE_CHANGED = "marcha:cancellation-storage-changed"

function getScope(orderId: number): CancellationScope {
  const auth = readAuth()
  if (!auth.token || (auth.role !== UserRole.ADMIN && auth.role !== UserRole.WAITER)) {
    throw new Error("Se requiere una sesión autorizada para cancelar")
  }
  const payload = jwtDecode<{sub?: string; restaurant_id?: number; role?: string}>(auth.token)
  const actorId = Number(payload.sub)
  const restaurantId = payload.restaurant_id
  if (typeof payload.sub !== "string" || !/^\d+$/.test(payload.sub) ||
      !Number.isSafeInteger(actorId) || actorId <= 0 ||
      typeof restaurantId !== "number" || !Number.isSafeInteger(restaurantId) ||
      restaurantId <= 0 || restaurantId !== auth.restaurantId || payload.role !== auth.role) {
    throw new Error("Identidad de sesión inválida")
  }
  return {api: API_URL, restaurantId, actorId, orderId}
}

export function getPendingCancellations(orderId: number): PendingCancellation[] {
  return listCancellationOperations(localStorage, getScope(orderId))
}

export function beginCancellation(orderId: number, itemId: number | null, reason: string): PendingCancellation {
  const op = createCancellationOperation(localStorage, getScope(orderId), itemId, reason, createOperationId)
  window.dispatchEvent(new Event(CANCELLATION_STORAGE_CHANGED))
  return op
}

// También protege remounts de la página dentro de la misma pestaña.
const inFlight = new Set<string>()
export async function confirmStoredCancellation(op: PendingCancellation): Promise<void> {
  const key = op.scope + op.operationId
  if (inFlight.has(key)) throw new Error("La operación ya está en curso")
  inFlight.add(key)
  try {
    await executeCancellationOperation(localStorage, getScope(op.orderId), op,
      (path, body) => apiFetch<unknown>(path, {
        method: "PATCH", body, suppressErrorToast: true
      }))
  } finally {
    inFlight.delete(key)
    window.dispatchEvent(new Event(CANCELLATION_STORAGE_CHANGED))
  }
}
