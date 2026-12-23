// Node 22.6+; node --experimental-strip-types --test tests/cancellationOperations.test.mjs
import test from "node:test"
import assert from "node:assert/strict"
import {
  cancellationScopeKey, createCancellationOperation, listCancellationOperations,
  executeCancellationOperation, CancellationOperationChanged
} from "../src/utils/cancellationOperations.ts"

class MemoryStorage {
  data = new Map()
  get length() { return this.data.size }
  key(i) { return [...this.data.keys()][i] ?? null }
  getItem(key) { return this.data.get(key) ?? null }
  setItem(key, value) { this.data.set(key, String(value)) }
  removeItem(key) { this.data.delete(key) }
}

const scope = {api: "/api", restaurantId: 1, actorId: 2, orderId: 22}
const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`
const make = (storage, itemId = 15, reason = "  Cambio de pedido  ", n = 1) =>
  createCancellationOperation(storage, scope, itemId, reason, () => id(n))
const pending = storage => listCancellationOperations(storage, scope)
const execute = (storage, operation, send) => executeCancellationOperation(storage, scope, operation, send)
const itemResponse = {id: 22, status: "SENT", items: [{id: 15, status: "CANCELLED"}, {id: 16, status: "SENT"}]}
const orderResponse = {id: 22, status: "CANCELLED", items: [{id: 15, status: "CANCELLED"}]}

test("persiste UUID, objetivo y motivo normalizado antes de enviar", () => {
  const storage = new MemoryStorage()
  const op = make(storage)
  assert.deepEqual(pending(storage), [op])
  assert.equal(op.reason, "Cambio de pedido")
  assert.equal(op.itemId, 15)
  assert.equal(op.operationId, id(1))
})

test("cancelación individual envía body correcto y elimina sólo después de verificar 200", async () => {
  const storage = new MemoryStorage(), op = make(storage)
  await execute(storage, op, async (path, body) => {
    assert.equal(path, "/order-items/15/cancel")
    assert.deepEqual(body, {operation_id: id(1), reason: "Cambio de pedido"})
    assert.deepEqual(pending(storage), [op])
    return itemResponse
  })
  assert.deepEqual(pending(storage), [])
})

test("cancelación completa usa endpoint de orden", async () => {
  const storage = new MemoryStorage(), op = make(storage, null)
  await execute(storage, op, async (path, body) => {
    assert.equal(path, "/orders/22/cancel")
    assert.equal(body.operation_id, op.operationId)
    return orderResponse
  })
  assert.deepEqual(pending(storage), [])
})

test("desconexión y recarga: reintento con idéntico cuerpo", async () => {
  const storage = new MemoryStorage(), op = make(storage)
  let first
  await assert.rejects(execute(storage, op, async (path, body) => {
    first = {path, body}
    throw Error("network")
  }))
  const restored = pending(storage)[0]
  await execute(storage, restored, async (path, body) => {
    assert.deepEqual({path, body}, first)
    return itemResponse
  })
  assert.deepEqual(pending(storage), [])
})

test("respuesta perdida después de commit: replay de la misma operación", async () => {
  const storage = new MemoryStorage(), op = make(storage)
  let commits = 0
  const applied = new Set()
  const backend = async (_, body) => {
    if (!applied.has(body.operation_id)) {
      commits++
      applied.add(body.operation_id)
      throw Error("connection lost after commit")
    }
    return itemResponse
  }
  await assert.rejects(execute(storage, op, backend))
  await execute(storage, pending(storage)[0], backend)
  assert.equal(commits, 1)
  assert.equal(pending(storage).length, 0)
})

for (const response of [
  null, {id: 23, status: "SENT", items: itemResponse.items},
  {id: 22, status: "SENT", items: [{id: 15, status: "SENT"}]},
  {id: 22, status: "SENT", items: [{id: 16, status: "CANCELLED"}]}
]) {
  test("respuesta no verificable conserva operación: " + JSON.stringify(response), async () => {
    const storage = new MemoryStorage(), op = make(storage)
    await assert.rejects(execute(storage, op, async () => response))
    assert.deepEqual(pending(storage), [op])
  })
}

for (const error of [
  {status: 503, code: "order_cancellation_busy"},
  {status: 503, code: "order_cancellation_timeout"},
  {status: 409, code: "order_cancellation_idempotency_conflict"},
  {status: 403, code: "permission_denied"},
  {status: 401},
  {status: 422},
  {status: 500},
  {status: 400, code: "unknown_business_error"}
]) {
  test("conservar identidad al recibir " + JSON.stringify(error), async () => {
    const storage = new MemoryStorage(), op = make(storage)
    await assert.rejects(execute(storage, op, async () => { throw error }))
    assert.deepEqual(pending(storage), [op])
  })
}

test("rechazo definitivo elimina el registro y permite UUID nuevo", async () => {
  const storage = new MemoryStorage(), op = make(storage)
  await assert.rejects(execute(storage, op, async () => {
    throw {status: 400, code: "item_invalid_transition"}
  }))
  assert.equal(pending(storage).length, 0)
  assert.notEqual(make(storage, 16, "Otro motivo", 2).operationId, op.operationId)
})

test("impide crear otra operación mientras haya una pendiente", () => {
  const storage = new MemoryStorage(), op = make(storage)
  assert.throws(() => make(storage, null, "Otro motivo", 2))
  assert.deepEqual(pending(storage), [op])
})

test("aislamiento por API, restaurante, actor y orden", async () => {
  const storage = new MemoryStorage(), op = make(storage)
  for (const altered of [{api: "http://other/api"}, {restaurantId: 9}, {actorId: 9}, {orderId: 9}]) {
    const other = {...scope, ...altered}
    assert.deepEqual(listCancellationOperations(storage, other), [])
    await assert.rejects(executeCancellationOperation(storage, other, op, assert.fail), CancellationOperationChanged)
  }
  assert.deepEqual(pending(storage), [op])
})

test("registrar varios UUID concurrentes no sobrescribe al primero", async () => {
  const storage = new MemoryStorage(), op = make(storage)
  // Simula la escritura de otra pestaña que leyó el almacenamiento vacío.
  const other = {...op, operationId: id(2), itemId: 16, reason: "Otro pedido"}
  storage.setItem(cancellationScopeKey(scope) + other.operationId, JSON.stringify(other))
  assert.equal(pending(storage).length, 2)
  await execute(storage, op, async () => itemResponse)
  assert.deepEqual(pending(storage), [other])
})

test("si otra pestaña resolvió la operación, el botón obsoleto no envía nada", async () => {
  const storage = new MemoryStorage(), op = make(storage)
  await execute(storage, op, async () => itemResponse)
  await assert.rejects(execute(storage, op, assert.fail), CancellationOperationChanged)
})

test("si se altera el motivo no se envía ni se elimina la intención", async () => {
  const storage = new MemoryStorage(), op = make(storage)
  await assert.rejects(execute(storage, {...op, reason: "Distinto"}, assert.fail), CancellationOperationChanged)
  assert.deepEqual(pending(storage), [op])
})

test("almacenamiento sin capacidad impide iniciar operación", () => {
  const storage = new MemoryStorage()
  storage.setItem = () => { throw Error("quota") }
  assert.throws(() => make(storage), /quota/)
  assert.deepEqual(pending(storage), [])
})

test("registro corrupto no se reemplaza ni se ignora", () => {
  const storage = new MemoryStorage()
  storage.setItem(cancellationScopeKey(scope) + id(1), "{")
  assert.throws(() => pending(storage))
  assert.throws(() => make(storage, 15, "Otro motivo", 2))
  assert.equal(storage.length, 1)
})

test("motivo vacío, excesivo y objetivo inválido no generan UUID", () => {
  const storage = new MemoryStorage()
  for (const [item, reason] of [[15, " "], [15, "a".repeat(501)], [-1, "Motivo"]]) {
    assert.throws(() => createCancellationOperation(storage, scope, item, reason, assert.fail))
  }
  assert.deepEqual(pending(storage), [])
})
