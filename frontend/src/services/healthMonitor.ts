import {
    getHealthSnapshot,
    type PrintWorkerStatus,
} from "./health"

// ---------------------------------------------------------------------------------------------
// Monitoriza la disponibilidad del backend.
//
// Una pérdida de conectividad no invalida la sesión.
// El monitor continúa funcionando hasta que se recupere el servidor.
// ---------------------------------------------------------------------------------------------

const HEALTH_CHECK_INTERVAL = 5000
const HEALTH_CHECK_TIMEOUT = 4000
const MAX_CONSECUTIVE_FAILURES = 3

let interval: ReturnType<typeof setInterval> | null = null
let consecutiveFailures = 0

let inFlight: AbortController | null = null

// -------------------------------------------------------
// Estado observable del trabajador de impresión.
// -------------------------------------------------------

let printingStatus: PrintWorkerStatus = "unknown"

const printingListeners = new Set<() => void>()


export function getPrintWorkerStatus(): PrintWorkerStatus {

    return printingStatus
}


export function subscribePrintWorkerStatus(
    listener: () => void
): () => void {

    printingListeners.add(listener)

    return () => {
        printingListeners.delete(listener)
    }
}


function publishPrintWorkerStatus(
    nextStatus: PrintWorkerStatus
): void {

    if (printingStatus === nextStatus) {

        return
    }

    printingStatus = nextStatus

    for (const listener of printingListeners) {

        listener()
    }
}

export function startHealthMonitor(): void {

    if (interval !== null) {
        return
    }

    interval = setInterval(async () => {

        // Evita consultas simultáneas.

        if (inFlight !== null) {
            return
        }

        const controller = new AbortController()

        inFlight = controller

        const timeout = setTimeout(
            () => controller.abort(),
            HEALTH_CHECK_TIMEOUT
        )

        try {

            const snapshot = await getHealthSnapshot(
                controller.signal
            )

            // Ignora resultados de un monitor detenido.

            if (inFlight !== controller) {
                return
            }

            publishPrintWorkerStatus(
                snapshot.printingStatus
            )

            const healthy = snapshot.healthy

            if (healthy) {

                if (
                    consecutiveFailures >=
                    MAX_CONSECUTIVE_FAILURES
                ) {
                    console.info("Conexión con el servidor recuperada")
                }

                consecutiveFailures = 0

                return
            }

            consecutiveFailures++

            if (
                consecutiveFailures ===
                MAX_CONSECUTIVE_FAILURES
            ) {
                console.warn("Servidor no disponible")
            }

        } finally {

            clearTimeout(timeout)

            if (inFlight === controller) {
                inFlight = null
            }
        }

    }, HEALTH_CHECK_INTERVAL)
}


export function stopHealthMonitor(): void {
    if (interval !== null) {
        clearInterval(interval)
        interval = null
    }
    inFlight?.abort()
    inFlight = null
    consecutiveFailures = 0
    publishPrintWorkerStatus("unknown")
}