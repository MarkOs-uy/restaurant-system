import {
    useEffect,
    useRef,
    useState,
    type SubmitEvent,
} from "react"

import Card from "./Card"

import { PrintJobActionType } from "../types/printJobAction"

import {
    PRINT_JOB_ACTION_LABELS,
    PRINT_JOB_STATUS_LABELS,
} from "../utils/printJobPresentation"

import {
    isPrintJobActionAllowed,
} from "../utils/printJobActionPolicy"

import {
    getApiErrorMessage,
} from "../utils/handleApiError"

import {

    observePrintJobAction,

    readPrintJobActionOperations,

    beginPrintJobAction,

    confirmStoredPrintJobAction,

    isDefinitivePrintJobActionRejection,

    PrintJobActionOperationChanged,

    PRINT_JOB_ACTION_STORAGE_CHANGED,

    type PrintJobActionObservation,

    type PendingPrintJobAction,

} from "../services/printJobAdministration"


interface Props {

    jobId: number

    onActionSettled: () => void
}


type ObservationView =

    | { kind: "loading" }

    | { kind: "error"; message: string }

    | {
        kind: "ready"
        observation: PrintJobActionObservation
    }


type PendingView =

    | { kind: "loading" }

    | { kind: "error"; message: string }

    | {
        kind: "ready"
        operations: PendingPrintJobAction[]
        inFlight: boolean
    }


type Feedback = {

    success: boolean

    message: string
}


// -------------------------------------------------------
// Consultar operaciones almacenadas localmente.
// -------------------------------------------------------

function readPendingView(jobId: number): PendingView {

    try {

        return {
            kind: "ready",
            ...readPrintJobActionOperations(jobId),
        }

    } catch (error) {

        return {

            kind: "error",

            message: getApiErrorMessage(error),
        }
    }
}


export default function PrintJobResolutionPanel({

    jobId,

    onActionSettled,

}: Props) {

    const [observationView, setObservationView] =
        useState<ObservationView>({ kind: "loading" })

    const [pendingView, setPendingView] =
        useState<PendingView>({ kind: "loading" })

    const [reloadObservation, setReloadObservation] =
        useState(0)

    const [reason, setReason] =
        useState("")

    const [verifiedDelivery, setVerifiedDelivery] =
        useState(false)

    const [sending, setSending] =
        useState(false)

    const [feedback, setFeedback] =
        useState<Feedback | null>(null)

    const mounted = useRef(false)

    const operationLock = useRef(false)


    // ---------------------------------------------------
    // Control del ciclo de vida.
    // ---------------------------------------------------

    useEffect(() => {

        mounted.current = true

        return () => {
            mounted.current = false
        }

    }, [])


    // ---------------------------------------------------
    // Sincronizar operaciones pendientes.
    //
    // Escucha cambios de la propia pestaña y de otras
    // pestañas que comparten el almacenamiento.
    // ---------------------------------------------------

    useEffect(() => {

        function synchronize() {

            setPendingView(
                readPendingView(jobId)
            )
        }

        synchronize()

        window.addEventListener(
            PRINT_JOB_ACTION_STORAGE_CHANGED,
            synchronize
        )

        window.addEventListener(
            "storage",
            synchronize
        )

        window.addEventListener(
            "authChanged",
            synchronize
        )

        return () => {

            window.removeEventListener(
                PRINT_JOB_ACTION_STORAGE_CHANGED,
                synchronize
            )

            window.removeEventListener(
                "storage",
                synchronize
            )

            window.removeEventListener(
                "authChanged",
                synchronize
            )
        }

    }, [jobId])


    // ---------------------------------------------------
    // Obtener el estado observado para una nueva acción.
    // ---------------------------------------------------

    useEffect(() => {

        let active = true

        const controller = new AbortController()

        async function loadObservation() {

            try {

                const observation =
                    await observePrintJobAction(
                        jobId,
                        controller.signal
                    )

                if (!active) return

                setObservationView({
                    kind: "ready",
                    observation,
                })

            } catch (error) {

                if (!active) return

                setObservationView({

                    kind: "error",

                    message: getApiErrorMessage(error),
                })
            }
        }

        void loadObservation()

        return () => {

            active = false

            controller.abort()
        }

    }, [jobId, reloadObservation])


    // ---------------------------------------------------
    // Obtener una nueva observación.
    //
    // No sustituye el estado de operaciones pendientes.
    // ---------------------------------------------------

    function refreshObservation() {

        setReason("")

        setVerifiedDelivery(false)

        setObservationView({ kind: "loading" })

        setPendingView(
            readPendingView(jobId)
        )

        setReloadObservation(value => value + 1)
    }


    // ---------------------------------------------------
    // Ejecutar una operación previamente almacenada.
    // ---------------------------------------------------

    async function executeStored(
        operation: PendingPrintJobAction
    ) {

        try {

            const result =
                await confirmStoredPrintJobAction(operation)

            if (!mounted.current) return

            setFeedback({

                success: true,

                message:
                    `Operación #${result.id} verificada correctamente.`,
            })

        } catch (error) {

            if (!mounted.current) return

            let message = getApiErrorMessage(error)

            if (
                error instanceof PrintJobActionOperationChanged
            ) {

                message +=
                    " Revisa las operaciones pendientes y el historial."

            } else if (
                isDefinitivePrintJobActionRejection(error)
            ) {

                message +=
                    " Consulta el estado actualizado antes de decidir nuevamente."

            } else {

                message +=
                    " No se pudo verificar el resultado. Revisa y recupera la operación original si sigue pendiente."
            }

            setFeedback({
                success: false,
                message,
            })

        } finally {

            operationLock.current = false

            if (mounted.current) {

                setSending(false)

                refreshObservation()

                onActionSettled()
            }
        }
    }


    // ---------------------------------------------------
    // Crear y confirmar una nueva entrega administrativa.
    // ---------------------------------------------------

    function confirmDelivery(
        event: SubmitEvent<HTMLFormElement>
    ) {

        event.preventDefault()

        if (

            operationLock.current ||

            sending ||

            pendingView.kind !== "ready" ||

            pendingView.inFlight ||

            pendingView.operations.length !== 0 ||

            observationView.kind !== "ready" ||

            !verifiedDelivery ||

            !reason.trim() ||

            Array.from(reason.trim()).length > 1000

        ) {
            return
        }

        const observation =
            observationView.observation

        if (
            !isPrintJobActionAllowed(
                observation.state.expected_status,
                PrintJobActionType.CONFIRM_DELIVERY
            )
        ) {
            return
        }

        operationLock.current = true

        setSending(true)

        setFeedback(null)

        try {

            // Primero persistimos la operación.

            const operation = beginPrintJobAction(

                observation,

                {
                    actionType:
                        PrintJobActionType.CONFIRM_DELIVERY,

                    reason,
                }
            )

            setReason("")

            setVerifiedDelivery(false)

            // Después ejecutamos la solicitud almacenada.

            void executeStored(operation)

        } catch (error) {

            operationLock.current = false

            setSending(false)

            setPendingView(
                readPendingView(jobId)
            )

            setFeedback({

                success: false,

                message: getApiErrorMessage(error),
            })
        }
    }


    // ---------------------------------------------------
    // Recuperar una confirmación previa.
    //
    // No exige que el estado actual siga siendo UNCERTAIN,
    // porque la primera solicitud pudo haberse confirmado.
    // ---------------------------------------------------

    function recoverOperation(
        operation: PendingPrintJobAction
    ) {

        if (

            operationLock.current ||

            sending ||

            pendingView.kind !== "ready" ||

            pendingView.inFlight ||

            operation.actionType !==
                PrintJobActionType.CONFIRM_DELIVERY

        ) {
            return
        }

        operationLock.current = true

        setSending(true)

        setFeedback(null)

        void executeStored(operation)
    }


    const busy =

        sending ||

        (
            pendingView.kind === "ready" &&
            pendingView.inFlight
        )


    const observation =

        observationView.kind === "ready"

            ? observationView.observation

            : null


    const operations =

        pendingView.kind === "ready"

            ? pendingView.operations

            : []


    const canConfirm =

        observation !== null &&

        pendingView.kind === "ready" &&

        operations.length === 0 &&

        isPrintJobActionAllowed(

            observation.state.expected_status,

            PrintJobActionType.CONFIRM_DELIVERY
        )

    return (

        <Card>

            <header className="print-jobs__header">

                <h3>Resolución administrativa</h3>

                <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={
                        busy ||
                        observationView.kind === "loading"
                    }
                    onClick={refreshObservation}
                >
                    Actualizar estado
                </button>

            </header>



            {feedback && (

                <p
                    role={feedback.success ? "status" : "alert"}
                    className={
                        feedback.success
                            ? "print-job-resolution__success"
                            : "print-jobs__warning"
                    }
                >
                    {feedback.message}
                </p>

            )}


            {observationView.kind === "loading" && (

                <p role="status">
                    Consultando estado administrativo...
                </p>

            )}


            {observationView.kind === "error" && (

                <p className="print-jobs__warning" role="alert">
                    {observationView.message}
                </p>

            )}


            {observation && (

                <div className="print-job-resolution__state">

                    <span>Estado observado:</span>

                    <span
                        className={`print-jobs__badge print-jobs__badge--${observation.state.expected_status.toLowerCase()}`}
                    >
                        {PRINT_JOB_STATUS_LABELS[
                            observation.state.expected_status
                        ]}
                    </span>

                    <small>
                        Intentos: {observation.state.expected_attempts}
                    </small>

                </div>

            )}


            {pendingView.kind === "error" && (

                <p className="print-jobs__warning" role="alert">

                    No se pudo consultar el almacenamiento
                    de operaciones pendientes.

                    {" "}

                    {pendingView.message}

                    {" "}

                    Las nuevas acciones están bloqueadas.

                </p>

            )}


            {operations.length > 0 && (

                <div className="print-job-resolution__pending">

                    <h3>Operaciones pendientes de verificación</h3>

                    <p className="print-jobs__warning">

                        Una operación anterior podría haberse
                        ejecutado sin que este dispositivo recibiera
                        una respuesta verificable.

                    </p>

                    {operations.map(operation => (

                        <article
                            className="print-job-actions__entry"
                            key={operation.request.operation_id}
                        >

                            <strong>
                                {PRINT_JOB_ACTION_LABELS[
                                    operation.actionType
                                ]}
                            </strong>

                            <p className="print-job-actions__reason">
                                Motivo: {operation.request.reason}
                            </p>

                            <p className="print-job-actions__reason">
                                UUID: {operation.request.operation_id}
                            </p>

                            {operation.actionType ===
                                PrintJobActionType.CONFIRM_DELIVERY ? (

                                <>

                                    <p className="print-jobs__notice">

                                        Al recuperar esta operación
                                        se utilizará la solicitud
                                        original. Si todavía no fue
                                        aplicada, podría ejecutarse ahora.

                                    </p>

                                    <button
                                        type="button"
                                        className="btn btn-secondary"
                                        disabled={busy}
                                        onClick={() =>
                                            recoverOperation(operation)
                                        }
                                    >
                                        Recuperar confirmación
                                    </button>

                                </>

                            ) : (

                                <p className="print-jobs__warning">
                                    Esta acción todavía no se puede
                                    recuperar desde este panel.
                                </p>

                            )}

                        </article>

                    ))}

                </div>

            )}


            {canConfirm && (

                <form
                    className="print-job-resolution__form"
                    onSubmit={confirmDelivery}
                >

                    <p>

                        Utiliza esta acción únicamente si has
                        verificado físicamente que la comanda
                        fue impresa.

                    </p>

                    <p className="print-jobs__notice">

                        La confirmación no realiza una nueva impresión.
                        Resuelve el trabajo y permite avanzar la cola.

                    </p>

                    <label>

                        Motivo de la confirmación

                        <textarea
                            rows={3}
                            required
                            maxLength={1000}
                            value={reason}
                            disabled={busy}
                            onChange={event =>
                                setReason(event.target.value)
                            }
                        />

                    </label>

                    <label className="print-job-resolution__checkbox">

                        <input
                            type="checkbox"
                            required
                            checked={verifiedDelivery}
                            disabled={busy}
                            onChange={event =>
                                setVerifiedDelivery(
                                    event.target.checked
                                )
                            }
                        />

                        He verificado físicamente la impresión
                        de esta comanda.

                    </label>

                    <button
                        type="submit"
                        className="btn btn-primary"
                        disabled={
                            busy ||
                            !verifiedDelivery ||
                            !reason.trim()
                        }
                    >
                        Confirmar entrega
                    </button>

                </form>

            )}


            {
                observation &&
                pendingView.kind === "ready" &&
                operations.length === 0 &&
                !canConfirm && (

                    <p className="print-jobs__notice">
                        La confirmación manual solo está disponible
                        para trabajos con entrega incierta.
                    </p>

                )
            }


            {busy && (

                <p role="status">
                    Operación administrativa en curso...
                </p>

            )}

        </Card>
    )
}