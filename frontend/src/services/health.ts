import { API_URL } from "../api"

export type PrintWorkerStatus =
    | "ok"
    | "starting"
    | "disabled"
    | "degraded"
    | "stalled"
    | "error"
    | "unknown"


export interface HealthSnapshot {

    healthy: boolean

    printingStatus: PrintWorkerStatus
}


function parsePrintingStatus(
    status: unknown
): PrintWorkerStatus {

    switch (status) {

        case "ok":
        case "starting":
        case "disabled":
        case "degraded":
        case "stalled":
        case "error":

            return status

        default:

            return "unknown"
    }
}


// -------------------------------------------------------
// Consultar disponibilidad y estado operativo del worker.
// -------------------------------------------------------

export async function getHealthSnapshot(
    signal?: AbortSignal
): Promise<HealthSnapshot> {

    try {

        const response = await fetch(
            `${API_URL}/health`,
            {
                signal,
                cache: "no-store",
            }
        )

        if (!response.ok) {

            return {
                healthy: false,
                printingStatus: "unknown",
            }
        }

        const data = await response.json()

        const healthy = data?.status === "ok"

        return {

            healthy,

            printingStatus: healthy
                ? parsePrintingStatus(data?.printing?.status)
                : "unknown",
        }

    } catch {

        return {
            healthy: false,
            printingStatus: "unknown",
        }
    }
}


// -------------------------------------------------------
// Mantener compatibilidad con los consumidores existentes.
// -------------------------------------------------------

export async function checkHealth(
    signal?: AbortSignal
): Promise<boolean> {

    const snapshot = await getHealthSnapshot(signal)

    return snapshot.healthy
}

// ---------------------------------------------------------------------------------------------
// Espera hasta que el backend vuelva a estar disponible o se alcance el timeout.
// Se utiliza principalmente durante el arranque/reinicio de la aplicación.
// ---------------------------------------------------------------------------------------------
export async function waitForServer(timeout = 60000, interval = 2000): Promise<boolean> {
    const deadline = Date.now() + timeout
    while (Date.now() < deadline) {
        if (await checkHealth()) {
            return true
        }
        await new Promise<void>(resolve => setTimeout(resolve, interval))
    }
    return false
}