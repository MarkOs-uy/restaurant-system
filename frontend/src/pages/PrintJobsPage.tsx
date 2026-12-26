import {
    useEffect,
    useRef,
    useState,
    type SubmitEvent,
} from "react"

import Page from "../components/Page"
import Card from "../components/Card"
import DataTable from "../components/DataTable"
import PrintJobDetailPanel from "../components/PrintJobDetailPanel"

import { apiFetch } from "../api"
import { wsService } from "../services/wsService"

import {
    listPrintJobs,
} from "../services/printJobs"

import {
    PrintJobStatus,
    type PrintJobFilters,
    type PrintJobPage,
} from "../types/printJob"

import type { PrinterSummary } from "../types/printer"
import type { Station } from "../types/station"

import { WSEvent } from "../types/webSocketEvents"

import { createRefreshQueue } from "../utils/refreshQueue"

import {
    PRINT_JOB_STATUS_LABELS,
    PRINT_JOB_STATUS_DESCRIPTIONS,
    KITCHEN_TICKET_TYPE_LABELS,
} from "../utils/printJobPresentation"

import "./PrintJobsPage.css"


const REFRESH_INTERVAL = 5000


interface FilterDraft {
    status: PrintJobStatus | ""
    printerId: string
    stationId: string
    orderId: string
}


interface JobQuery {
    filters: PrintJobFilters
    page: number
}


interface JobSnapshot {
    query: JobQuery
    result: PrintJobPage
    updatedAt: string
}


const EMPTY_FILTERS: FilterDraft = {
    status: "",
    printerId: "",
    stationId: "",
    orderId: "",
}


function formatDate(value: string | null): string {

    if (!value) return "—"

    return new Date(value).toLocaleString("es-UY")
}


function parseIdentifier(value: string): number | undefined {

    const normalized = value.trim()

    if (!normalized) return undefined

    if (!/^[1-9]\d*$/.test(normalized)) {
        throw new Error("Ingrese un identificador válido.")
    }

    const id = Number(normalized)

    if (!Number.isSafeInteger(id)) {
        throw new Error("Ingrese un identificador válido.")
    }

    return id
}


export default function PrintJobsPage() {

    const [draft, setDraft] =
        useState<FilterDraft>(EMPTY_FILTERS)

    const [query, setQuery] =
        useState<JobQuery>({
            filters: {},
            page: 0,
        })

    const [snapshot, setSnapshot] =
        useState<JobSnapshot | null>(null)

    const [failedQuery, setFailedQuery] =
        useState<JobQuery | null>(null)

    const [filterError, setFilterError] =
        useState("")

    const [printers, setPrinters] =
        useState<PrinterSummary[]>([])

    const [stations, setStations] =
        useState<Station[]>([])

    const [catalogError, setCatalogError] =
        useState(false)

    const refreshJobs =
        useRef<(() => Promise<void>) | null>(null)

    const refreshCatalogs =
        useRef<(() => Promise<void>) | null>(null)

    const [selectedJobId, setSelectedJobId] =
        useState<number | null>(null)

    const detailTrigger =
        useRef<HTMLButtonElement | null>(null)


    // -------------------------------------------------------
    // Catálogos de impresoras y estaciones.
    //
    // Incluye dispositivos y estaciones inactivos porque
    // pueden estar asociados a trabajos históricos.
    // -------------------------------------------------------

    useEffect(() => {

        let active = true

        const controller = new AbortController()

        const queue = createRefreshQueue(

            async () => {

                const options = {
                    signal: controller.signal,
                    suppressErrorToast: true,
                }

                const [
                    printerResult,
                    activeStationResult,
                    inactiveStationResult,
                ] = await Promise.allSettled([

                    apiFetch<PrinterSummary[]>(
                        "/printers/",
                        options,
                    ),

                    apiFetch<Station[]>(
                        "/stations/?active=true",
                        options,
                    ),

                    apiFetch<Station[]>(
                        "/stations/?active=false",
                        options,
                    ),

                ])

                if (!active) return

                if (printerResult.status === "fulfilled") {
                    setPrinters(printerResult.value)
                }

                const stationsLoaded =
                    activeStationResult.status === "fulfilled" &&
                    inactiveStationResult.status === "fulfilled"

                if (
                    activeStationResult.status === "fulfilled" &&
                    inactiveStationResult.status === "fulfilled"
                ) {

                    setStations([
                        ...activeStationResult.value,
                        ...inactiveStationResult.value,
                    ])
                }

                setCatalogError(
                    printerResult.status !== "fulfilled" ||
                    !stationsLoaded
                )

            },

            () => {

                if (active) {
                    setCatalogError(true)
                }
            },
        )

        const refresh = () => {
            void queue.request()
        }

        const handleVisibility = () => {

            if (!document.hidden) {
                refresh()
            }
        }

        refreshCatalogs.current = queue.request

        const unsubscribe = wsService.subscribe(event => {

            if (
                event.type === WSEvent.PRINTER_UPDATED ||
                event.type === WSEvent.STATION_UPDATED
            ) {
                refresh()
            }
        })

        document.addEventListener(
            "visibilitychange",
            handleVisibility,
        )

        window.addEventListener("online", refresh)

        refresh()

        return () => {

            active = false

            queue.dispose()

            controller.abort()

            unsubscribe()

            document.removeEventListener(
                "visibilitychange",
                handleVisibility,
            )

            window.removeEventListener("online", refresh)

            refreshCatalogs.current = null
        }

    }, [])


    // -------------------------------------------------------
    // Consulta de trabajos de impresión.
    //
    // Cada cambio de filtros o página invalida la consulta
    // anterior y cancela sus peticiones pendientes.
    // -------------------------------------------------------

    useEffect(() => {

        let active = true

        const controller = new AbortController()

        const queue = createRefreshQueue(

            async () => {

                const result = await listPrintJobs(
                    query.filters,
                    query.page,
                    controller.signal,
                )

                if (!active) return

                setSnapshot({
                    query,
                    result,
                    updatedAt: new Date().toISOString(),
                })

                setFailedQuery(null)
            },

            () => {

                if (active) {
                    setFailedQuery(query)
                }
            },
        )

        const refresh = () => {
            void queue.request()
        }

        const refreshIfVisible = () => {

            if (!document.hidden) {
                refresh()
            }
        }

        refreshJobs.current = queue.request

        refresh()

        const interval = window.setInterval(
            refreshIfVisible,
            REFRESH_INTERVAL,
        )

        document.addEventListener(
            "visibilitychange",
            refreshIfVisible,
        )

        window.addEventListener(
            "online",
            refreshIfVisible,
        )

        return () => {

            active = false

            queue.dispose()

            controller.abort()

            window.clearInterval(interval)

            document.removeEventListener(
                "visibilitychange",
                refreshIfVisible,
            )

            window.removeEventListener(
                "online",
                refreshIfVisible,
            )

            refreshJobs.current = null
        }

    }, [query])


    // -------------------------------------------------------
    // Filtros y navegación.
    // -------------------------------------------------------

    function applyFilters(event: SubmitEvent<HTMLFormElement>) {

        event.preventDefault()

        try {

            const filters: PrintJobFilters = {}

            if (draft.status) {
                filters.status = draft.status
            }

            const printerId = parseIdentifier(draft.printerId)
            const stationId = parseIdentifier(draft.stationId)
            const orderId = parseIdentifier(draft.orderId)

            if (printerId !== undefined) {
                filters.printer_id = printerId
            }

            if (stationId !== undefined) {
                filters.station_id = stationId
            }

            if (orderId !== undefined) {
                filters.order_id = orderId
            }

            setFilterError("")
            closeDetail(false)
            setQuery({
                filters,
                page: 0,
            })

        } catch (error) {

            setFilterError(
                error instanceof Error
                    ? error.message
                    : "Filtros inválidos."
            )
        }
    }


    function clearFilters() {
        setDraft(EMPTY_FILTERS)
        setFilterError("")
        closeDetail(false)
        setQuery({
            filters: {},
            page: 0,
        })
    }


    function refreshAll() {

        void refreshCatalogs.current?.()

        void refreshJobs.current?.()
    }


    function changePage(direction: -1 | 1) {
        closeDetail(false)
        setQuery(current => ({
            ...current,
            page: Math.max(0, current.page + direction),
        }))
    }

    function closeDetail(restoreFocus = true) {
        setSelectedJobId(null)
        if (restoreFocus && detailTrigger.current?.isConnected) {
            detailTrigger.current.focus()
        }
        detailTrigger.current = null
    }

    // Nunca presentamos resultados de una consulta anterior
    // como si correspondieran a los filtros actuales.

    const currentSnapshot =
        snapshot?.query === query ? snapshot : null

    const loadFailed = failedQuery === query

    const loading = !currentSnapshot && !loadFailed

    const jobs = currentSnapshot?.result.jobs ?? []

    const hasNext =
        currentSnapshot?.result.hasNext ?? false


    const printerNames = new Map(
        printers.map(printer => [printer.id, printer.name])
    )

    const stationNames = new Map(
        stations.map(station => [station.id, station.name])
    )


    return (

        <Page title="Monitor de impresión">

            <div className="print-jobs-page">

                <Card>

                    <h3>Filtros</h3>

                    <form onSubmit={applyFilters}>

                        <div className="print-jobs__filters">

                            <label>
                                Estado

                                <select
                                    value={draft.status}
                                    onChange={event => setDraft(current => ({
                                        ...current,
                                        status: event.target.value as PrintJobStatus | "",
                                    }))}
                                >
                                    <option value="">Todos</option>

                                    {Object.values(PrintJobStatus).map(status => (
                                        <option key={status} value={status}>
                                            {PRINT_JOB_STATUS_LABELS[status]}
                                        </option>
                                    ))}
                                </select>
                            </label>

                            <label>
                                Impresora

                                <select
                                    value={draft.printerId}
                                    onChange={event => setDraft(current => ({
                                        ...current,
                                        printerId: event.target.value,
                                    }))}
                                >
                                    <option value="">Todas</option>

                                    {printers.map(printer => (
                                        <option key={printer.id} value={printer.id}>
                                            {printer.name}
                                            {!printer.active && " (inactiva)"}
                                        </option>
                                    ))}
                                </select>
                            </label>

                            <label>
                                Estación

                                <select
                                    value={draft.stationId}
                                    onChange={event => setDraft(current => ({
                                        ...current,
                                        stationId: event.target.value,
                                    }))}
                                >
                                    <option value="">Todas</option>

                                    {stations.map(station => (
                                        <option key={station.id} value={station.id}>
                                            {station.name}
                                            {!station.active && " (inactiva)"}
                                        </option>
                                    ))}
                                </select>
                            </label>

                            <label>
                                Número de orden

                                <input
                                    type="text"
                                    inputMode="numeric"
                                    value={draft.orderId}
                                    placeholder="ID de orden"
                                    onChange={event => setDraft(current => ({
                                        ...current,
                                        orderId: event.target.value,
                                    }))}
                                />
                            </label>

                        </div>

                        {filterError && (
                            <p className="print-jobs__warning" role="alert">
                                {filterError}
                            </p>
                        )}

                        {catalogError && (
                            <p className="print-jobs__warning">
                                No se pudieron actualizar todos los catálogos.
                                Se utilizarán los nombres disponibles o sus identificadores.
                            </p>
                        )}

                        <div className="print-jobs__actions">

                            <button
                                type="submit"
                                className="btn btn-primary"
                            >
                                Aplicar filtros
                            </button>

                            <button
                                type="button"
                                className="btn btn-secondary"
                                onClick={clearFilters}
                            >
                                Limpiar filtros
                            </button>

                            <button
                                type="button"
                                className="btn btn-secondary"
                                onClick={refreshAll}
                            >
                                Actualizar
                            </button>

                        </div>

                    </form>

                </Card>

                {selectedJobId !== null && (
                    <PrintJobDetailPanel
                        key={selectedJobId}
                        jobId={selectedJobId}
                        onClose={() => closeDetail()}
                        onActionSettled={() => {
                            void refreshJobs.current?.()
                        }}
                    />
                )}

                <Card>

                    <div className="print-jobs__header">

                        <h3>Trabajos de impresión</h3>

                        <small>
                            {currentSnapshot
                                ? `Última actualización: ${formatDate(currentSnapshot.updatedAt)}`
                                : "Actualización automática cada 5 segundos"}
                        </small>

                    </div>

                    <p className="print-jobs__notice">
                        El estado Enviado indica una transmisión exitosa,
                        no una confirmación física de impresión.
                    </p>

                    {loadFailed && (
                        <p className="print-jobs__warning" role="alert">

                            {currentSnapshot
                                ? "No se pudo actualizar la información. Los datos mostrados pueden estar desactualizados."
                                : "No se pudo consultar los trabajos de impresión."}

                        </p>
                    )}

                    {loading ? (

                        <p>Cargando trabajos...</p>

                    ) : (

                        <DataTable>

                            <thead>
                                <tr>
                                    <th>ID</th>
                                    <th>Fecha</th>
                                    <th>Orden</th>
                                    <th>Estación</th>
                                    <th>Impresora</th>
                                    <th>Tipo</th>
                                    <th>Estado</th>
                                    <th>Intentos</th>
                                    <th>Información</th>
                                    <th>Acciones</th>
                                </tr>
                            </thead>

                            <tbody>

                                {currentSnapshot && jobs.length === 0 && (
                                    <tr>
                                        <td colSpan={10}>
                                            No hay trabajos para esta consulta.
                                        </td>
                                    </tr>
                                )}

                                {jobs.map(job => (

                                    <tr key={job.id}>

                                        <td>#{job.id}</td>

                                        <td>
                                            {formatDate(job.created_at)}
                                        </td>

                                        <td>#{job.order_id}</td>

                                        <td>
                                            {stationNames.get(job.station_id)
                                                ?? `Estación #${job.station_id}`}
                                        </td>

                                        <td>
                                            {printerNames.get(job.printer_id)
                                                ?? `Impresora #${job.printer_id}`}
                                        </td>

                                        <td>
                                            {KITCHEN_TICKET_TYPE_LABELS[job.ticket_type]}
                                        </td>

                                        <td>

                                            <span
                                                className={`print-jobs__badge print-jobs__badge--${job.status.toLowerCase()}`}
                                                title={PRINT_JOB_STATUS_DESCRIPTIONS[job.status]}
                                            >
                                                {PRINT_JOB_STATUS_LABELS[job.status]}
                                            </span>

                                        </td>

                                        <td>
                                            {job.attempts} / {job.max_attempts}
                                        </td>

                                        <td className="print-jobs__information">

                                            {job.authorized_resend && (
                                                <small>Reenvío autorizado</small>
                                            )}

                                            {job.status === PrintJobStatus.RETRY_WAIT && (
                                                <small>
                                                    Próximo intento: {formatDate(job.next_attempt_at)}
                                                </small>
                                            )}

                                            {(job.last_error_code || job.last_error) && (

                                                <small>

                                                    Último error registrado:

                                                    <span>
                                                        {job.last_error_code}
                                                    </span>

                                                    <span>
                                                        {job.last_error}
                                                    </span>

                                                </small>
                                            )}

                                        </td>

                                        <td>

                                            <button
                                                type="button"
                                                className="btn btn-secondary"
                                                aria-expanded={selectedJobId === job.id}
                                                aria-controls={
                                                    selectedJobId === job.id
                                                        ? "print-job-detail"
                                                        : undefined
                                                }
                                                onClick={event => {

                                                    if (selectedJobId === job.id) {

                                                        closeDetail()

                                                        return
                                                    }

                                                    detailTrigger.current = event.currentTarget

                                                    setSelectedJobId(job.id)
                                                }}
                                            >
                                                {selectedJobId === job.id
                                                    ? "Cerrar detalle"
                                                    : "Ver detalle"}
                                            </button>

                                        </td>

                                    </tr>
                                ))}

                            </tbody>

                        </DataTable>

                    )}

                    <div className="print-jobs__pagination">

                        <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={query.page === 0}
                            onClick={() => changePage(-1)}
                        >
                            Anterior
                        </button>

                        <span>Página {query.page + 1}</span>

                        <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={!hasNext || loadFailed}
                            onClick={() => changePage(1)}
                        >
                            Siguiente
                        </button>

                    </div>

                </Card>

            </div>

        </Page>
    )
}