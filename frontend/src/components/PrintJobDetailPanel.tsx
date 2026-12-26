import {
    useEffect,
    useRef,
    useState,
} from "react"

import Card from "./Card"

import { getPrintJobDetail } from "../services/printJobs"
import PrintJobActionsPanel from "./PrintJobActionsPanel"
import PrintJobResolutionPanel from "./PrintJobResolutionPanel"

import type {
    PrintJobDetailResponse,
} from "../types/printJob"

import {
    KITCHEN_TICKET_TYPE_LABELS,
} from "../utils/printJobPresentation"


interface Props {
    jobId: number
    onClose: () => void
    onActionSettled: () => void
}

type DetailState =
    | { kind: "loading" }
    | { kind: "error"; message: string }
    | { kind: "loaded"; job: PrintJobDetailResponse }


export default function PrintJobDetailPanel({
    jobId,
    onClose,
    onActionSettled,
}: Props) {

    const [state, setState] =
        useState<DetailState>({ kind: "loading" })

    const [reload, setReload] =
        useState(0)

    const panelRef = useRef<HTMLElement>(null)

    const [historyRevision, setHistoryRevision] =
    useState(0)

    function handleActionSettled() {
        setHistoryRevision(current => current + 1)
        onActionSettled()
    }

    // -------------------------------------------------------
    // Llevar el foco al panel cuando se abre.
    // -------------------------------------------------------

    useEffect(() => {

        panelRef.current?.focus({
            preventScroll: true,
        })

        panelRef.current?.scrollIntoView({
            block: "start",
        })

    }, [])


    // -------------------------------------------------------
    // Consultar la instantánea histórica.
    //
    // La comanda no necesita polling porque su contenido
    // histórico es inmutable.
    // -------------------------------------------------------

    useEffect(() => {

        let active = true

        const controller = new AbortController()

        async function loadDetail() {

            try {

                const job = await getPrintJobDetail(
                    jobId,
                    controller.signal
                )

                if (!active) return

                setState({
                    kind: "loaded",
                    job,
                })

            } catch (error) {

                if (!active) return

                const invalidPayload =
                    typeof error === "object" &&
                    error !== null &&
                    "code" in error &&
                    error.code === "print_job_invalid_payload"

                setState({
                    kind: "error",
                    message: invalidPayload
                        ? "No se pudo interpretar la comanda histórica almacenada."
                        : "No se pudo consultar el detalle del trabajo.",
                })
            }
        }

        void loadDetail()

        return () => {

            active = false

            controller.abort()
        }

    }, [jobId, reload])


    function retry() {

        setState({ kind: "loading" })

        setReload(current => current + 1)
    }


    const payload =
        state.kind === "loaded"
            ? state.job.payload
            : null


    return (

        <section
            id="print-job-detail"
            ref={panelRef}
            tabIndex={-1}
            aria-labelledby="print-job-detail-title"
            className="print-job-detail"
        >

            <Card>

                <header className="print-jobs__header">

                    <h3 id="print-job-detail-title">
                        Detalle histórico — Trabajo #{jobId}
                    </h3>

                    <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={onClose}
                    >
                        Cerrar detalle
                    </button>

                </header>


                {state.kind === "loading" && (

                    <p role="status">
                        Cargando comanda histórica...
                    </p>

                )}


                {state.kind === "error" && (

                    <div>

                        <p
                            className="print-jobs__warning"
                            role="alert"
                        >
                            {state.message}
                        </p>

                        <button
                            type="button"
                            className="btn btn-secondary"
                            onClick={retry}
                        >
                            Volver a consultar
                        </button>

                    </div>

                )}


                {payload && (

                    <>

                        <p className="print-jobs__notice">
                            Contenido histórico registrado al generar
                            la comanda. No implica confirmación física
                            de su impresión.
                        </p>


                        <dl className="print-job-detail__metadata">

                            <div>
                                <dt>Restaurante</dt>
                                <dd>{payload.restaurant_name}</dd>
                            </div>

                            <div>
                                <dt>Mesa</dt>
                                <dd>{payload.table_number}</dd>
                            </div>

                            <div>
                                <dt>Orden</dt>
                                <dd>#{payload.order_id}</dd>
                            </div>

                            <div>
                                <dt>Estación original</dt>
                                <dd>{payload.station_name}</dd>
                            </div>

                            <div>
                                <dt>Tipo de comanda</dt>
                                <dd>
                                    {KITCHEN_TICKET_TYPE_LABELS[
                                        payload.ticket_type
                                    ]}
                                </dd>
                            </div>

                            <div>
                                <dt>Usuario que realizó el envío</dt>
                                <dd>{payload.sent_by_username}</dd>
                            </div>

                            <div>

                                <dt>Fecha de envío de la comanda</dt>

                                <dd>
                                    <time
                                        dateTime={payload.sent_at}
                                        title={payload.sent_at}
                                    >
                                        {new Date(
                                            payload.sent_at
                                        ).toLocaleString("es-UY")}
                                    </time>
                                </dd>

                            </div>

                        </dl>


                        <h3>Productos incluidos</h3>

                        <ul className="print-job-detail__items">

                            {payload.items.map((item, index) => (

                                <li
                                    key={`${item.order_item_id}-${index}`}
                                    className="print-job-detail__item"
                                >

                                    <div className="print-job-detail__product">

                                        <strong>
                                            {item.quantity} × {item.product_name}
                                        </strong>

                                        <small>
                                            Ítem #{item.order_item_id}
                                        </small>

                                    </div>

                                    {item.notes && (

                                        <p className="print-job-detail__notes">
                                            <strong>Notas: </strong>
                                            {item.notes}
                                        </p>

                                    )}

                                    {item.cancellation_reason && (

                                        <p className="print-job-detail__cancellation">
                                            <strong>Motivo de cancelación: </strong>
                                            {item.cancellation_reason}
                                        </p>

                                    )}

                                </li>

                            ))}

                        </ul>

                    </>

                )}

            </Card>

            <PrintJobResolutionPanel
                key={jobId}
                jobId={jobId}
                onActionSettled={handleActionSettled}
            />

            <PrintJobActionsPanel
                key={`${jobId}-${historyRevision}`}
                jobId={jobId}
            />

        </section>
    )
}