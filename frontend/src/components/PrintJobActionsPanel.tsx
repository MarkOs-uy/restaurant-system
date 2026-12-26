import {
    useEffect,
    useState,
} from "react"

import Card from "./Card"

import {
    listPrintJobActions,
} from "../services/printJobActions"

import {
    PrintJobActionType,
    type PrintJobActionResponse,
    type PrintJobActionPage,
} from "../types/printJobAction.ts"

import {
    PRINT_JOB_ACTION_LABELS,
    PRINT_JOB_STATUS_LABELS,
} from "../utils/printJobPresentation"


interface Props {
    jobId: number
}


type HistoryState =
    | { kind: "loading" }
    | { kind: "error" }
    | { kind: "loaded"; result: PrintJobActionPage }


function duplicateRiskAcknowledged(
    action: PrintJobActionResponse
): boolean {

    if (
        action.action_type !==
        PrintJobActionType.RETRY_UNCERTAIN
    ) {
        return false
    }

    const request = action.details.request

    return (
        typeof request === "object" &&
        request !== null &&
        "duplicate_risk_acknowledged" in request &&
        request.duplicate_risk_acknowledged === true
    )
}


export default function PrintJobActionsPanel({
    jobId,
}: Props) {

    const [query, setQuery] =
        useState({ page: 0 })

    const [state, setState] =
        useState<HistoryState>({
            kind: "loading",
        })


    // -------------------------------------------------------
    // Consultar el historial administrativo.
    // -------------------------------------------------------

    useEffect(() => {

        let active = true

        const controller = new AbortController()

        async function loadHistory() {

            try {

                const result = await listPrintJobActions(
                    jobId,
                    query.page,
                    controller.signal
                )

                if (!active) return

                setState({
                    kind: "loaded",
                    result,
                })

            } catch {

                if (!active) return

                setState({ kind: "error" })
            }
        }

        void loadHistory()

        return () => {

            active = false

            controller.abort()
        }

    }, [jobId, query])


    function loadPage(page: number) {

        setState({ kind: "loading" })

        setQuery({ page })
    }


    const actions =
        state.kind === "loaded"
            ? state.result.actions
            : []

    const hasNext =
        state.kind === "loaded" &&
        state.result.hasNext


    return (

        <Card>

            <header className="print-jobs__header">

                <h3>Historial administrativo</h3>

                <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={state.kind === "loading"}
                    onClick={() => loadPage(0)}
                >
                    Actualizar historial
                </button>

            </header>

            <p className="print-jobs__notice">
                Registro de intervenciones administrativas.
                No incluye los reintentos automáticos del worker.
            </p>


            {state.kind === "loading" && (

                <p role="status">
                    Cargando historial...
                </p>

            )}


            {state.kind === "error" && (

                <p
                    className="print-jobs__warning"
                    role="alert"
                >
                    No se pudo consultar el historial administrativo.
                </p>

            )}


            {state.kind === "loaded" && actions.length === 0 && (

                <p className="print-jobs__notice">
                    {query.page === 0
                        ? "No hay acciones administrativas registradas."
                        : "No hay acciones en esta página."}
                </p>

            )}


            <div className="print-job-actions">

                {actions.map(action => (

                    <article
                        className="print-job-actions__entry"
                        key={action.id}
                    >

                        <header className="print-job-actions__header">

                            <strong>
                                {PRINT_JOB_ACTION_LABELS[action.action_type]}
                            </strong>

                            <small>
                                <time
                                    dateTime={action.created_at}
                                    title={action.created_at}
                                >
                                    {new Date(
                                        action.created_at
                                    ).toLocaleString("es-UY")}
                                </time>
                            </small>

                        </header>


                        <div className="print-job-actions__transition">

                            <span
                                className={`print-jobs__badge print-jobs__badge--${action.previous_status.toLowerCase()}`}
                            >
                                {PRINT_JOB_STATUS_LABELS[action.previous_status]}
                            </span>

                            <span aria-label="cambió a">→</span>

                            <span
                                className={`print-jobs__badge print-jobs__badge--${action.resulting_status.toLowerCase()}`}
                            >
                                {PRINT_JOB_STATUS_LABELS[action.resulting_status]}
                            </span>

                        </div>


                        <dl className="print-job-actions__metadata">

                            <div>
                                <dt>Responsable</dt>
                                <dd>Usuario #{action.actor_id}</dd>
                            </div>

                            <div>
                                <dt>Intentos acumulados</dt>
                                <dd>
                                    {action.previous_attempts}
                                    {" → "}
                                    {action.resulting_attempts}
                                </dd>
                            </div>

                            <div>
                                <dt>Máximo de intentos</dt>
                                <dd>
                                    {action.previous_max_attempts}
                                    {" → "}
                                    {action.resulting_max_attempts}
                                </dd>
                            </div>

                            {action.related_job_id !== null && (

                                <div>
                                    <dt>Trabajo relacionado</dt>
                                    <dd>#{action.related_job_id}</dd>
                                </div>

                            )}

                        </dl>


                        <p className="print-job-actions__reason">
                            <strong>Motivo: </strong>
                            {action.reason}
                        </p>


                        {duplicateRiskAcknowledged(action) && (

                            <p className="print-jobs__warning">
                                El administrador aceptó explícitamente
                                el riesgo de una impresión duplicada.
                            </p>

                        )}


                        <details className="print-job-actions__technical">

                            <summary>Información técnica de auditoría</summary>

                            <p>Acción #{action.id}</p>

                            <p>
                                Operación: {action.operation_id}
                            </p>

                            <pre>
                                {JSON.stringify(
                                    action.details,
                                    null,
                                    2
                                )}
                            </pre>

                        </details>

                    </article>
                ))}

            </div>


            <div className="print-jobs__pagination">

                <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={
                        query.page === 0 ||
                        state.kind === "loading"
                    }
                    onClick={() => loadPage(query.page - 1)}
                >
                    Anterior
                </button>

                <span>Página {query.page + 1}</span>

                <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={!hasNext}
                    onClick={() => loadPage(query.page + 1)}
                >
                    Siguiente
                </button>

            </div>

        </Card>
    )
}