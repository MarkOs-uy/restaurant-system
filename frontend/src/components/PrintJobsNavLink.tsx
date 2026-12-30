import {
    useEffect,
    useState,
    useSyncExternalStore,
} from "react"

import { Link } from "react-router-dom"

import {
    getPrintWorkerStatus,
    subscribePrintWorkerStatus,
} from "../services/healthMonitor"

import type {
    PrintWorkerStatus,
} from "../services/health"

import {
    getPrintJobAttentionSummary,
    type PrintJobAttentionSummary,
} from "../services/printJobAttention"

import { UserRole } from "../types/userRole"


const REFRESH_INTERVAL = 5000

const REQUEST_TIMEOUT = 12000


const WORKER_LABELS: Record<PrintWorkerStatus, string> = {

    ok: "Operativo",

    starting: "Iniciando",

    disabled: "Deshabilitado",

    degraded: "Degradado",

    stalled: "Sin actividad",

    error: "Error del worker",

    unknown: "Estado desconocido",
}


interface Props {

    token: string

    restaurantId: number
}


interface AttentionView {

    status: "loading" | "ready" | "stale"

    summary: PrintJobAttentionSummary | null
}


export default function PrintJobsNavLink({
    token,
    restaurantId,
}: Props) {

    const workerStatus = useSyncExternalStore(
        subscribePrintWorkerStatus,
        getPrintWorkerStatus
    )

    const [view, setView] = useState<AttentionView>({

        status: "loading",

        summary: null,
    })


    // ---------------------------------------------------
    // Consultar incidencias de la sesión actual.
    // ---------------------------------------------------

    useEffect(() => {

        let active = true

        let inFlight: AbortController | null = null

        function sameSession(): boolean {

            return (

                localStorage.getItem("token") === token &&

                localStorage.getItem("role") === UserRole.ADMIN &&

                Number(
                    localStorage.getItem("restaurant_id")
                ) === restaurantId
            )
        }

        async function refresh() {

            if (
                !active ||
                inFlight !== null ||
                !sameSession()
            ) {

                return
            }

            const controller = new AbortController()

            inFlight = controller

            const timeout = setTimeout(
                () => controller.abort(),
                REQUEST_TIMEOUT
            )

            try {

                const summary =
                    await getPrintJobAttentionSummary(
                        token,
                        controller.signal
                    )

                if (!active || !sameSession()) return

                if (controller.signal.aborted) {

                    throw new Error(
                        "Consulta de impresión cancelada."
                    )
                }

                setView({

                    status: "ready",

                    summary,
                })

            } catch {

                if (!active || !sameSession()) return

                setView(current => ({

                    ...current,

                    status: "stale",
                }))

            } finally {

                clearTimeout(timeout)

                if (inFlight === controller) {

                    inFlight = null
                }
            }
        }

        void refresh()

        const interval = setInterval(
            () => void refresh(),
            REFRESH_INTERVAL
        )

        return () => {

            active = false

            clearInterval(interval)

            inFlight?.abort()
        }

    }, [token, restaurantId])


    const summary = view.summary

    const total = summary?.total ?? 0

    const fresh = view.status === "ready"

    const showCount = !fresh || total > 0

    const countLabel = fresh
        ? String(total)
        : total > 0 ? `${total}?` : "?"


    const attentionDescription = fresh && summary

        ? (
            `${summary.total} incidencias. ` +
            `Bloqueados: ${summary.blocked}. ` +
            `Fallidos: ${summary.failed}. ` +
            `Entrega incierta: ${summary.uncertain}.`
        )

        : view.status === "loading"

            ? "Consultando incidencias de impresión."

            : "Información de incidencias no actualizada."


    return (

        <Link
            to="/admin/print-jobs"
            className="print-monitor-link"
            aria-label={
                `Monitor de impresión. ${attentionDescription} ` +
                `Worker: ${WORKER_LABELS[workerStatus]}.`
            }
        >

            Monitor de impresión

            {showCount && (

                <span
                    className={
                        "print-monitor-link__count" +
                        (fresh ? "" : " is-stale")
                    }
                    title={attentionDescription}
                >
                    {countLabel}
                </span>

            )}

            <span
                className={
                    `print-monitor-link__worker is-${workerStatus}`
                }
                title="Estado operativo del servicio de impresión"
            >

                {WORKER_LABELS[workerStatus]}

            </span>

        </Link>
    )
}