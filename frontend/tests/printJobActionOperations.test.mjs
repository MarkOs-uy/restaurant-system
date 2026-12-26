import test from "node:test"
import assert from "node:assert/strict"

import {
    printJobActionScopeKey,
    createPrintJobActionOperation,
    listPrintJobActionOperations,
    executePrintJobActionOperation,
    PrintJobActionOperationChanged,
} from "../src/utils/printJobActionOperations.ts"

import {
    getAvailablePrintJobActions,
    parsePrintJobActionState,
} from "../src/utils/printJobActionPolicy.ts"


class MemoryStorage {

    data = new Map()

    get length() {
        return this.data.size
    }

    key(index) {
        return [...this.data.keys()][index] ?? null
    }

    getItem(key) {
        return this.data.get(key) ?? null
    }

    setItem(key, value) {
        this.data.set(key, String(value))
    }

    removeItem(key) {
        this.data.delete(key)
    }
}


const scope = {
    api: "/api",
    restaurantId: 1,
    actorId: 2,
    jobId: 22,
}


const id = n =>
    `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`


const timestamp = "2026-12-23T18:38:46.545973Z"


function observed(status = "UNCERTAIN") {

    return {
        expected_status: status,
        expected_attempts: 1,
        expected_started_at: timestamp,
        expected_last_action_id: null,
    }
}


function draft(actionType = "RETRY_UNCERTAIN", overrides = {}) {

    const statuses = {
        DISCARD: "PENDING",
        RETRY_NOW: "RETRY_WAIT",
        UNBLOCK: "BLOCKED",
        RETRY_FAILED: "FAILED",
        CONFIRM_DELIVERY: "UNCERTAIN",
        RETRY_UNCERTAIN: "UNCERTAIN",
    }

    const base = {
        actionType,
        state: observed(statuses[actionType]),
        reason: "  Intervencion administrativa  ",
    }

    if (
        actionType === "RETRY_FAILED" ||
        actionType === "RETRY_UNCERTAIN"
    ) {
        base.additionalAttempts = 6
    }

    if (actionType === "RETRY_UNCERTAIN") {
        base.duplicateRiskAcknowledged = true
    }

    if (actionType === "UNBLOCK") {
        base.additionalAttempts = null
    }

    return {
        ...base,
        ...overrides,
    }
}


const make = (
    storage,
    operation = draft(),
    n = 22,
    context = scope
) => createPrintJobActionOperation(
    storage,
    context,
    operation,
    () => id(n)
)


const pending = (storage, context = scope) =>
    listPrintJobActionOperations(storage, context)


// -------------------------------------------------------
// 1. Politica de acciones administrativas.
// -------------------------------------------------------

test("matriz de acciones permitidas", () => {

    const expected = {

        PENDING: ["DISCARD"],

        PROCESSING: [],

        RETRY_WAIT: ["RETRY_NOW", "DISCARD"],

        BLOCKED: ["UNBLOCK", "DISCARD"],

        FAILED: ["RETRY_FAILED", "DISCARD"],

        UNCERTAIN: [
            "CONFIRM_DELIVERY",
            "RETRY_UNCERTAIN",
            "DISCARD",
        ],

        SENT: [],

        DISCARDED: [],

        CONFIRMED: [],
    }

    for (const [status, actions] of Object.entries(expected)) {

        assert.deepEqual(
            getAvailablePrintJobActions(status),
            actions
        )
    }
})


// -------------------------------------------------------
// 2. Precision temporal.
// -------------------------------------------------------

test("conserva el timestamp con microsegundos", () => {

    const state = observed()

    assert.deepEqual(
        parsePrintJobActionState(state),
        state
    )

    const offset = {
        ...state,
        expected_started_at:
            "2026-12-23T15:38:46.545973-03:00",
    }

    assert.deepEqual(
        parsePrintJobActionState(offset),
        offset
    )
})


// -------------------------------------------------------
// 3. Estado administrativo invalido.
// -------------------------------------------------------

test("rechaza estados observados invalidos", () => {

    for (const invalid of [

        { expected_status: "UNKNOWN" },

        { expected_attempts: -1 },

        { expected_attempts: 1.5 },

        { expected_attempts: "1" },

        { expected_started_at: "2026-12-23T18:38:46" },

        { expected_started_at: "invalid" },

        { expected_last_action_id: 0 },

        { expected_last_action_id: undefined },

    ]) {

        assert.throws(() =>
            parsePrintJobActionState({
                ...observed(),
                ...invalid,
            })
        )
    }
})


// -------------------------------------------------------
// 4. Persistencia completa.
// -------------------------------------------------------

test("persiste UUID, estado observado y autorizacion", () => {

    const storage = new MemoryStorage()

    const operation = make(storage)

    assert.deepEqual(operation.request, {

        operation_id: id(22),

        reason: "Intervencion administrativa",

        ...observed(),

        additional_attempts: 6,

        duplicate_risk_acknowledged: true,
    })

    assert.deepEqual(
        pending(storage),
        [operation]
    )
})


// -------------------------------------------------------
// 5. Recuperacion despues de recargar.
// -------------------------------------------------------

test("recupera la misma solicitud despues de una recarga", () => {

    const storage = new MemoryStorage()

    const operation = make(storage)

    const reloadedStorage = new MemoryStorage()

    reloadedStorage.data = new Map(storage.data)

    assert.deepEqual(
        pending(reloadedStorage),
        [operation]
    )
})


// -------------------------------------------------------
// 6. Acciones sin parametros adicionales.
// -------------------------------------------------------

test("acciones basicas contienen solo los campos requeridos", () => {

    for (const action of [
        "DISCARD",
        "RETRY_NOW",
        "CONFIRM_DELIVERY",
    ]) {

        const storage = new MemoryStorage()

        const input = draft(action)

        const operation = make(storage, input)

        assert.deepEqual(operation.request, {
            operation_id: id(22),
            reason: "Intervencion administrativa",
            ...input.state,
        })
    }
})


// -------------------------------------------------------
// 7. Desbloqueo.
// -------------------------------------------------------

test("desbloqueo conserva o amplía el presupuesto", () => {

    for (const attempts of [null, 6]) {

        const operation = make(
            new MemoryStorage(),
            draft("UNBLOCK", {
                additionalAttempts: attempts,
            })
        )

        assert.equal(
            operation.request.additional_attempts,
            attempts
        )
    }
})


// -------------------------------------------------------
// 8. Nuevo ciclo.
// -------------------------------------------------------

test("reintento fallido conserva los intentos observados", () => {

    const operation = make(
        new MemoryStorage(),
        draft("RETRY_FAILED")
    )

    assert.equal(operation.request.expected_attempts, 1)

    assert.equal(operation.request.additional_attempts, 6)
})


// -------------------------------------------------------
// 9. Operacion pendiente.
// -------------------------------------------------------

test("impide crear otra operacion pendiente", () => {

    const storage = new MemoryStorage()

    const first = make(storage)

    assert.throws(() =>
        make(storage, draft("CONFIRM_DELIVERY"), 23)
    )

    assert.deepEqual(pending(storage), [first])
})


// -------------------------------------------------------
// 10. Aislamiento por contexto.
// -------------------------------------------------------

test("aislamiento por API, restaurante, actor y trabajo", () => {

    const storage = new MemoryStorage()

    const first = make(storage)

    for (const context of [

        { ...scope, api: "/other-api" },

        { ...scope, restaurantId: 2 },

        { ...scope, actorId: 3 },

        { ...scope, jobId: 23 },

    ]) {

        assert.deepEqual(
            pending(storage, context),
            []
        )
    }

    assert.deepEqual(pending(storage), [first])
})


// -------------------------------------------------------
// 11. Contexto invalido.
// -------------------------------------------------------

test("rechaza identidades administrativas invalidas", () => {

    for (const invalid of [

        { api: "" },

        { restaurantId: 0 },

        { actorId: -1 },

        { jobId: 1.5 },

    ]) {

        assert.throws(() =>
            printJobActionScopeKey({
                ...scope,
                ...invalid,
            })
        )
    }
})


// -------------------------------------------------------
// 12. UUID v4.
// -------------------------------------------------------

test("rechaza identificadores no validos", () => {

    const storage = new MemoryStorage()

    for (const invalid of [

        "invalid",

        "00000000-0000-1000-8000-000000000022",

        "00000000-0000-4000-0000-000000000022",

    ]) {

        assert.throws(() =>
            createPrintJobActionOperation(
                storage,
                scope,
                draft(),
                () => invalid
            )
        )
    }

    assert.equal(storage.length, 0)
})


// -------------------------------------------------------
// 13. Motivo.
// -------------------------------------------------------

test("valida el motivo administrativo", () => {

    for (const reason of ["", "   ", "a".repeat(1001)]) {

        const storage = new MemoryStorage()

        assert.throws(() =>
            make(storage, draft("DISCARD", { reason }))
        )

        assert.equal(storage.length, 0)
    }

    const operation = make(
        new MemoryStorage(),
        draft("DISCARD", {
            reason: "a".repeat(1000),
        })
    )

    assert.equal(operation.request.reason.length, 1000)
})


// -------------------------------------------------------
// 14. Transicion administrativa invalida.
// -------------------------------------------------------

test("impide acciones incompatibles con el estado", () => {

    const storage = new MemoryStorage()

    assert.throws(() =>

        make(storage, draft("DISCARD", {
            state: observed("PROCESSING"),
        }))
    )

    assert.equal(storage.length, 0)
})


// -------------------------------------------------------
// 15. Accion no implementada.
// -------------------------------------------------------

test("no admite REPRINT", () => {

    const storage = new MemoryStorage()

    assert.throws(() =>

        make(storage, draft("REPRINT", {
            state: observed("SENT"),
        }))
    )

    assert.equal(storage.length, 0)
})


// -------------------------------------------------------
// 16. Presupuesto de intentos.
// -------------------------------------------------------

test("rechaza presupuestos fuera del rango permitido", () => {

    for (const attempts of [

        0, -1, 21, 1.5, "6", null,

    ]) {

        const storage = new MemoryStorage()

        assert.throws(() =>

            make(storage, draft("RETRY_FAILED", {
                additionalAttempts: attempts,
            }))
        )

        assert.equal(storage.length, 0)
    }
})


// -------------------------------------------------------
// 17. Riesgo de duplicacion.
// -------------------------------------------------------

test("exige reconocimiento explicito del riesgo", () => {

    for (const acknowledged of [

        false, undefined, null, 1, "true",

    ]) {

        const storage = new MemoryStorage()

        assert.throws(() =>

            make(storage, draft("RETRY_UNCERTAIN", {
                duplicateRiskAcknowledged: acknowledged,
            }))
        )

        assert.equal(storage.length, 0)
    }
})


// -------------------------------------------------------
// 18. Campos adicionales no permitidos.
// -------------------------------------------------------

test("rechaza solicitudes almacenadas con campos adicionales", () => {

    const storage = new MemoryStorage()

    const operation = make(
        storage,
        draft("CONFIRM_DELIVERY")
    )

    const key = operation.scope + operation.request.operation_id

    const corrupted = {

        ...operation,

        request: {
            ...operation.request,
            additional_attempts: 6,
        },
    }

    storage.setItem(key, JSON.stringify(corrupted))

    assert.throws(() => pending(storage))

    assert.equal(storage.length, 1)
})


// -------------------------------------------------------
// 19. Registro corrupto.
// -------------------------------------------------------

test("no elimina ni sobrescribe un registro corrupto", () => {

    const storage = new MemoryStorage()

    const operation = make(storage)

    const key = operation.scope + operation.request.operation_id

    storage.setItem(key, "{invalid-json")

    assert.throws(() => pending(storage))

    assert.throws(() =>
        make(storage, draft(), 23)
    )

    assert.equal(
        storage.getItem(key),
        "{invalid-json"
    )
})


// -------------------------------------------------------
// 20. Identidad inconsistente.
// -------------------------------------------------------

test("detecta una clave que no coincide con el UUID", () => {

    const storage = new MemoryStorage()

    const operation = make(storage)

    const incorrectKey = operation.scope + id(23)

    storage.removeItem(
        operation.scope + operation.request.operation_id
    )

    storage.setItem(
        incorrectKey,
        JSON.stringify(operation)
    )

    assert.throws(() => pending(storage))
})


// -------------------------------------------------------
// 21. Fallo de persistencia.
// -------------------------------------------------------

test("detecta que el almacenamiento no conservo la operacion", () => {

    const storage = new MemoryStorage()

    storage.setItem = () => {}

    assert.throws(() => make(storage))

    assert.equal(storage.length, 0)
})


// -------------------------------------------------------
// 22. Operaciones independientes de dos pestanas.
// -------------------------------------------------------

test("conserva dos operaciones creadas concurrentemente", () => {

    const tabA = new MemoryStorage()

    const tabB = new MemoryStorage()

    const first = make(tabA, draft(), 22)

    const second = make(tabB, draft(), 23)

    // Simula que ambas pestanas observaron inicialmente
    // un almacenamiento sin operaciones pendientes.

    for (const [key, value] of tabB.data) {

        tabA.setItem(key, value)
    }

    assert.deepEqual(
        pending(tabA),
        [first, second]
    )

    assert.throws(() =>
        make(tabA, draft(), 24)
    )
})

const execute = (storage, operation, send, context = scope) =>

    executePrintJobActionOperation(
        storage,
        context,
        operation,
        send
    )


function auditResponse(operation) {

    const request = operation.request

    const statuses = {

        DISCARD: "DISCARDED",

        RETRY_NOW: "RETRY_WAIT",

        UNBLOCK: "PENDING",

        RETRY_FAILED: "PENDING",

        CONFIRM_DELIVERY: "CONFIRMED",

        RETRY_UNCERTAIN: "PENDING",
    }

    return {

        id: 3,

        restaurant_id: scope.restaurantId,

        print_job_id: operation.jobId,

        actor_id: scope.actorId,

        operation_id: request.operation_id,

        action_type: operation.actionType,

        previous_status: request.expected_status,

        resulting_status: statuses[operation.actionType],

        reason: request.reason,

        previous_attempts: request.expected_attempts,

        resulting_attempts: request.expected_attempts,

        previous_max_attempts: 6,

        resulting_max_attempts:
            request.additional_attempts == null
                ? 6
                : request.expected_attempts +
                    request.additional_attempts,

        related_job_id: null,

        details: {

            schema_version: 1,

            request: {

                ...request,

                expected_started_at:
                    request.expected_started_at
                        ?.replace(/Z$/, "+00:00") ?? null,
            },

            previous: {},

            resulting: {},
        },

        created_at: "2026-12-23T19:35:28.645471Z",
    }
}

test("las seis acciones utilizan su endpoint correspondiente", async () => {

    const endpoints = {

        DISCARD: "discard",

        RETRY_NOW: "retry-now",

        UNBLOCK: "unblock",

        RETRY_FAILED: "retry-failed",

        CONFIRM_DELIVERY: "confirm-delivery",

        RETRY_UNCERTAIN: "retry-uncertain",
    }

    for (const [action, endpoint] of Object.entries(endpoints)) {

        const storage = new MemoryStorage()

        const op = make(storage, draft(action))

        const response = auditResponse(op)

        const result = await execute(
            storage,
            op,
            async (path, body) => {

                assert.equal(
                    path,
                    `/print-jobs/22/${endpoint}`
                )

                assert.deepEqual(body, op.request)

                assert.deepEqual(pending(storage), [op])

                return response
            }
        )

        assert.deepEqual(result, response)

        assert.deepEqual(pending(storage), [])
    }
})


test("desconexion y recuperacion conservan la solicitud completa", async () => {

    const storage = new MemoryStorage()

    const op = make(storage)

    let first

    await assert.rejects(
        execute(storage, op, async (path, body) => {

            first = { path, body }

            throw new Error("Network error")
        })
    )

    const recovered = pending(storage)[0]

    await execute(storage, recovered, async (path, body) => {

        assert.deepEqual(
            { path, body },
            first
        )

        return auditResponse(recovered)
    })

    assert.deepEqual(pending(storage), [])
})


test("respuesta perdida despues del commit no aplica dos veces", async () => {

    const storage = new MemoryStorage()

    const op = make(storage)

    const committed = new Map()

    let commits = 0

    async function backend(_, body) {

        const operationId = body.operation_id

        if (committed.has(operationId)) {

            const existing = committed.get(operationId)

            assert.deepEqual(body, existing.request)

            return existing.response
        }

        commits++

        committed.set(operationId, {
            request: { ...body },
            response: auditResponse(op),
        })

        throw new Error("Connection lost after commit")
    }

    await assert.rejects(
        execute(storage, op, backend)
    )

    await execute(
        storage,
        pending(storage)[0],
        backend
    )

    assert.equal(commits, 1)

    assert.deepEqual(pending(storage), [])
})


test("auditoria acepta el mismo instante con distinta zona horaria", async () => {

    const storage = new MemoryStorage()

    const op = make(
        storage,
        draft("RETRY_UNCERTAIN", {

            state: {

                ...observed(),

                expected_started_at:
                    "2026-12-23T15:38:46.545973-03:00",
            },
        })
    )

    const response = auditResponse(op)

    response.details.request.expected_started_at =
        "2026-12-23T18:38:46.545973+00:00"

    await execute(storage, op, async () => response)

    assert.deepEqual(pending(storage), [])
})


test("diferencia de un microsegundo invalida la respuesta", async () => {

    const storage = new MemoryStorage()

    const op = make(storage)

    const response = auditResponse(op)

    response.details.request.expected_started_at =
        "2026-12-23T18:38:46.545974+00:00"

    await assert.rejects(
        execute(storage, op, async () => response)
    )

    assert.deepEqual(pending(storage), [op])
})


test("no elimina la operacion ante respuestas no verificables", async () => {

    for (const change of [

        { actor_id: 99 },

        { restaurant_id: 99 },

        { print_job_id: 99 },

        { operation_id: id(23) },

        { action_type: "DISCARD" },

        { resulting_status: "SENT" },

        { resulting_attempts: 2 },

        { resulting_max_attempts: 8 },

        { reason: "Otro motivo" },

        { details: {} },

    ]) {

        const storage = new MemoryStorage()

        const op = make(storage)

        const response = {
            ...auditResponse(op),
            ...change,
        }

        await assert.rejects(
            execute(storage, op, async () => response)
        )

        assert.deepEqual(pending(storage), [op])
    }
})


test("auditoria con diferente estado observado no resuelve operacion", async () => {

    const storage = new MemoryStorage()

    const op = make(storage)

    const response = auditResponse(op)

    response.details.request.expected_last_action_id = 15

    await assert.rejects(
        execute(storage, op, async () => response)
    )

    assert.deepEqual(pending(storage), [op])
})


test("rechazos definitivos eliminan la operacion", async () => {

    for (const code of [

        "print_job_action_state_conflict",

        "print_job_invalid_status",

        "print_job_invalid_payload",

        "print_job_attempts_exhausted",

        "print_job_attempts_limit_exceeded",

        "printer_inactive",

    ]) {

        const storage = new MemoryStorage()

        const op = make(storage)

        await assert.rejects(
            execute(storage, op, async () => {

                throw { status: 409, code }
            })
        )

        assert.deepEqual(pending(storage), [])
    }
})


test("errores inciertos conservan la operacion", async () => {

    for (const error of [

        { status: 503, code: "print_job_action_busy" },

        { status: 503, code: "print_job_action_timeout" },

        { status: 409, code: "print_job_action_idempotency_conflict" },

        { status: 403, code: "permission_denied" },

        { status: 401 },

        { status: 422 },

        { status: 500 },

        { status: 400, code: "unknown_error" },

    ]) {

        const storage = new MemoryStorage()

        const op = make(storage)

        await assert.rejects(
            execute(storage, op, async () => {

                throw error
            })
        )

        assert.deepEqual(pending(storage), [op])
    }
})


test("una operacion resuelta por otra pestana no vuelve a enviarse", async () => {

    const storage = new MemoryStorage()

    const op = make(storage)

    storage.removeItem(
        op.scope + op.request.operation_id
    )

    let sends = 0

    await assert.rejects(

        execute(storage, op, async () => {

            sends++

            return auditResponse(op)

        }),

        PrintJobActionOperationChanged
    )

    assert.equal(sends, 0)
})


test("una solicitud modificada no puede reutilizar el UUID", async () => {

    const storage = new MemoryStorage()

    const op = make(storage)

    const modified = {

        ...op,

        request: {

            ...op.request,

            reason: "Motivo modificado",
        },
    }

    let sends = 0

    await assert.rejects(

        execute(storage, modified, async () => {

            sends++

            return auditResponse(op)

        }),

        PrintJobActionOperationChanged
    )

    assert.equal(sends, 0)

    assert.deepEqual(pending(storage), [op])
})


test("una operacion no puede ejecutarse desde otro contexto", async () => {

    const storage = new MemoryStorage()

    const op = make(storage)

    let sends = 0

    await assert.rejects(

        execute(storage, op, async () => {

            sends++

            return auditResponse(op)

        }, {

            ...scope,

            actorId: 99,

        }),

        PrintJobActionOperationChanged
    )

    assert.equal(sends, 0)

    assert.deepEqual(pending(storage), [op])
})


test("resolver una operacion no elimina la de otra pestana", async () => {

    const tabA = new MemoryStorage()

    const tabB = new MemoryStorage()

    const first = make(tabA, draft(), 22)

    const second = make(tabB, draft(), 23)

    for (const [key, value] of tabB.data) {

        tabA.setItem(key, value)
    }

    await execute(tabA, first, async () =>
        auditResponse(first)
    )

    assert.deepEqual(pending(tabA), [second])
})