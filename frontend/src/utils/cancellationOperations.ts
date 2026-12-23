// Persistencia por actor, restaurante, API y orden. No depende de React.
export type CancellationScope = {
  api: string
  restaurantId: number
  actorId: number
  orderId: number
}

export type PendingCancellation = {
  operationId: string
  scope: string
  orderId: number
  itemId: number | null
  reason: string
}

type StorageLike = Pick<Storage, "getItem" | "setItem" | "removeItem" | "key" | "length">
type Send = (path: string, body: { operation_id: string; reason: string }) => Promise<unknown>

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function positive(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

export function cancellationScopeKey(scope: CancellationScope): string {
  if (!positive(scope.orderId) || !positive(scope.actorId) || !positive(scope.restaurantId)) {
    throw new Error("Identidad de cancelación inválida")
  }
  return "marcha:order-cancellation:v1:" +
    encodeURIComponent(JSON.stringify([scope.api, scope.restaurantId, scope.actorId, scope.orderId])) + ":"
}

function validReason(value: unknown): value is string {
  return typeof value === "string" && value.trim() === value &&
    value.length > 0 && value.length <= 500
}

function parseOperation(raw: string, prefix: string, key: string, orderId: number): PendingCancellation {
  const value: unknown = JSON.parse(raw)
  if (!isRecord(value) ||
      value.scope !== prefix ||
      value.orderId !== orderId ||
      typeof value.operationId !== "string" ||
      !UUID.test(value.operationId) ||
      key !== prefix + value.operationId ||
      !(value.itemId === null || positive(value.itemId)) ||
      !validReason(value.reason)) {
    throw new Error("Registro de cancelación pendiente inválido; requiere revisión")
  }
  return {
    scope: prefix, operationId: value.operationId, orderId,
    itemId: value.itemId, reason: value.reason
  }
}

export function listCancellationOperations(storage: StorageLike, scope: CancellationScope): PendingCancellation[] {
  const prefix = cancellationScopeKey(scope)
  const keys = new Set<string>()
  for (let index = 0; index < storage.length; index++) {
    const key = storage.key(index)
    if (key?.startsWith(prefix)) keys.add(key)
  }
  const result: PendingCancellation[] = []
  for (const key of keys) {
    const raw = storage.getItem(key)
    if (raw !== null) result.push(parseOperation(raw, prefix, key, scope.orderId))
  }
  return result.sort((a, b) => a.operationId.localeCompare(b.operationId))
}

export function createCancellationOperation(
  storage: StorageLike, scope: CancellationScope, itemId: number | null,
  reason: string, createId: () => string
): PendingCancellation {
  const prefix = cancellationScopeKey(scope)
  const trimmed = reason.trim()
  if (!(itemId === null || positive(itemId)) || !validReason(trimmed)) {
    throw new Error("Motivo u objetivo de cancelación inválido")
  }
  if (listCancellationOperations(storage, scope).length !== 0) {
    throw new Error("Ya existe una cancelación sin resolver")
  }
  const operationId = createId()
  if (!UUID.test(operationId)) throw new Error("UUID de cancelación inválido")
  const operation: PendingCancellation = {
    scope: prefix, operationId, orderId: scope.orderId, itemId, reason: trimmed
  }
  // Clave propia por UUID: dos pestañas que creen simultáneamente nunca
  // sobrescriben la identidad de la otra. No es un mutex entre pestañas.
  const key = prefix + operationId
  if (storage.getItem(key) !== null) throw new Error("UUID ya existente")
  storage.setItem(key, JSON.stringify(operation))
  if (storage.getItem(key) !== JSON.stringify(operation)) {
    throw new Error("No se pudo conservar la cancelación")
  }
  return operation
}

function sameOperation(a: PendingCancellation, b: PendingCancellation): boolean {
  return a.scope === b.scope && a.operationId === b.operationId &&
    a.orderId === b.orderId && a.itemId === b.itemId && a.reason === b.reason
}

export class CancellationOperationChanged extends Error {
  constructor() {
    super("La cancelación pendiente cambió. Actualiza la orden.")
    this.name = "CancellationOperationChanged"
  }
}

function isConfirmed(value: unknown, op: PendingCancellation): boolean {
  if (!isRecord(value) || value.id !== op.orderId ||
      typeof value.status !== "string" || !Array.isArray(value.items)) return false
  if (op.itemId === null) {
    return value.status === "CANCELLED" &&
      value.items.every(item => isRecord(item) && item.status === "CANCELLED")
  }
  return value.items.some(item =>
    isRecord(item) && item.id === op.itemId && item.status === "CANCELLED")
}

export function isDefinitiveCancellationRejection(error: unknown): boolean {
  if (!isRecord(error) || (error.status !== 400 && error.status !== 409)) return false
  // Estos rechazos de negocio se producen antes de commit y después de
  // comprobar el replay. No borrar por HTTP genérico, permisos o conflicto.
  return typeof error.code === "string" && [
    "invalid_operation",
    "item_invalid_transition",
    "invalid_transition",
    "order_already_closed",
    "order_already_cancelled",
    "print_job_invalid_payload"
  ].includes(error.code)
}

export async function executeCancellationOperation(
  storage: StorageLike, scope: CancellationScope, op: PendingCancellation, send: Send
): Promise<void> {
  const prefix = cancellationScopeKey(scope)
  if (op.scope !== prefix || op.orderId !== scope.orderId) throw new CancellationOperationChanged()
  const key = prefix + op.operationId
  const raw = storage.getItem(key)
  if (raw === null || !sameOperation(parseOperation(raw, prefix, key, scope.orderId), op)) {
    throw new CancellationOperationChanged()
  }

  const clear = () => {
    // Nunca eliminar registros de otra operación o que hayan cambiado.
    if (storage.getItem(key) === raw) storage.removeItem(key)
  }

  const path = op.itemId === null
    ? `/orders/${op.orderId}/cancel`
    : `/order-items/${op.itemId}/cancel`
  let response: unknown
  try {
    response = await send(path, {operation_id: op.operationId, reason: op.reason})
  } catch (error: unknown) {
    if (isDefinitiveCancellationRejection(error)) clear()
    throw error
  }

  if (!isConfirmed(response, op)) throw new Error("Respuesta de cancelación no verificable")
  clear()
}
