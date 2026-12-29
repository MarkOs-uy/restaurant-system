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

    type PrintJobActionIntent,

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

const RESOLUTION_ACTIONS = [
    PrintJobActionType.CONFIRM_DELIVERY,
    PrintJobActionType.RETRY_NOW,
    PrintJobActionType.UNBLOCK,
    PrintJobActionType.RETRY_FAILED,
    PrintJobActionType.RETRY_UNCERTAIN,
    PrintJobActionType.DISCARD,
] as const

type ResolutionAction = typeof RESOLUTION_ACTIONS[number]

function isResolutionAction(
    action: PrintJobActionType
): action is ResolutionAction {

    return RESOLUTION_ACTIONS.some(
        candidate => candidate === action
    )
}

const RESOLUTION_TEXT = {

    CONFIRM_DELIVERY: {

        title: "Confirmar entrega",

        description:
            "Utiliza esta acción únicamente si has verificado físicamente que la comanda fue impresa.",

        notice:
            "La confirmación no realiza una nueva impresión. Resuelve el trabajo y permite avanzar la cola.",

        reasonLabel: "Motivo de la confirmación",

        acknowledgement:
            "He verificado físicamente la impresión de esta comanda.",

        recoveryLabel: "Recuperar confirmación",
    },

    DISCARD: {

        title: "Descartar trabajo",

        description:
            "Utiliza esta acción cuando hayas decidido que el trabajo de impresión no debe continuar.",

        notice:
            "El descarte no cancela el pedido ni sus productos. Tampoco revierte una impresión ya realizada. El trabajo permanece registrado en el historial y permite avanzar la cola.",

        reasonLabel: "Motivo del descarte",

        acknowledgement:
            "Comprendo que este trabajo no volverá a procesarse automáticamente y que el pedido no será cancelado.",

        recoveryLabel: "Recuperar descarte",
    },

    RETRY_NOW: {

        title: "Reintentar ahora",

        description:
            "Permite solicitar un nuevo intento sin esperar al momento programado.",

        notice:
            "La solicitud no imprime directamente. El worker procesará el trabajo cuando la cola lo permita. No se amplía el límite de intentos.",

        reasonLabel: "Motivo del reintento",

        acknowledgement:
            "Autorizo adelantar el próximo intento de impresión.",

        recoveryLabel: "Recuperar solicitud de reintento",
    },

    UNBLOCK: {

        title: "Desbloquear trabajo",

        description:
            "Permite devolver a la cola un trabajo bloqueado después de solucionar la causa del bloqueo.",

        notice:
            "El desbloqueo no realiza una impresión inmediata. Puedes conservar los intentos restantes o autorizar un nuevo ciclo.",

        reasonLabel: "Motivo del desbloqueo",

        acknowledgement:
            "Autorizo desbloquear el trabajo con el presupuesto de intentos seleccionado.",

        recoveryLabel: "Recuperar desbloqueo",
    },

    RETRY_FAILED: {

        title: "Autorizar nuevo ciclo",

        description:
            "Permite devolver a la cola un trabajo fallido después de revisar la causa del fallo.",

        notice:
            "Se conservarán los intentos acumulados y se autorizará un nuevo ciclo de impresión. La solicitud no imprime directamente.",

        reasonLabel: "Motivo de la autorización",

        acknowledgement:
            "Autorizo un nuevo ciclo con la cantidad de intentos indicada.",

        recoveryLabel: "Recuperar autorización",
    },

    RETRY_UNCERTAIN: {

        title: "Autorizar reenvío incierto",

        description:
            "No se puede determinar con certeza si la comanda original fue impresa.",

        notice:
            "Verifica físicamente la impresora antes de continuar. Autorizar un reenvío puede generar una comanda duplicada y provocar una doble preparación del pedido.",

        reasonLabel: "Motivo de la autorización de reenvío",

        acknowledgement:
            "Reconozco el riesgo de impresión duplicada y autorizo expresamente el reenvío de esta comanda.",

        recoveryLabel: "Recuperar autorización de reenvío",
    },

} as const


function buildResolutionIntent(
    action: ResolutionAction,
    reason: string,
    additionalAttempts: number | null,
    acknowledged: boolean
): PrintJobActionIntent {

    switch (action) {

        case PrintJobActionType.CONFIRM_DELIVERY:

            return {
                actionType: action,
                reason,
            }

        case PrintJobActionType.DISCARD:

            return {
                actionType: action,
                reason,
            }

        case PrintJobActionType.RETRY_NOW:

            return {
                actionType: action,
                reason,
            }

        case PrintJobActionType.UNBLOCK:

            return {
                actionType: action,
                reason,
                additionalAttempts,
            }

        case PrintJobActionType.RETRY_FAILED:

            if (additionalAttempts === null) {
                throw new Error(
                    "Debe indicar los intentos del nuevo ciclo."
                )
            }

            return {
                actionType: action,
                reason,
                additionalAttempts,
            }

        case PrintJobActionType.RETRY_UNCERTAIN:

            if (additionalAttempts === null) {
                throw new Error(
                    "Debe indicar los intentos autorizados."
                )
            }

            if (!acknowledged) {
                throw new Error(
                    "Debe reconocer el riesgo de impresión duplicada."
                )
            }

            return {
                actionType: action,
                reason,
                additionalAttempts,
                duplicateRiskAcknowledged: true,
            }
    }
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

    const [actionChoice, setActionChoice] =
        useState<ResolutionAction | null>(null)

    const [acknowledged, setAcknowledged] =
        useState(false)

    const [sending, setSending] =
        useState(false)

    const [feedback, setFeedback] =
        useState<Feedback | null>(null)

    const mounted = useRef(false)

    const operationLock = useRef(false)

    const [unblockMode, setUnblockMode] =
        useState<"keep" | "new">("keep")

    const [additionalAttemptsInput, setAdditionalAttemptsInput] =
        useState("6")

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

        setActionChoice(null)

        resetActionForm()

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
    function submitAction(
        event: SubmitEvent<HTMLFormElement>
    ) {

        event.preventDefault()

        if (
            operationLock.current ||
            busy ||
            !canStartAction ||
            selectedAction === null ||
            observation === null ||
            !acknowledged ||
            !reasonValid ||
            !actionParametersValid
        ) {
            return
        }

        if (
            !isPrintJobActionAllowed(
                observation.state.expected_status,
                selectedAction
            )
        ) {
            return
        }

        operationLock.current = true

        setSending(true)

        setFeedback(null)

        try {

            const operation = beginPrintJobAction(
                observation,
                buildResolutionIntent(
                    selectedAction,
                    reason,
                    additionalAttempts,
                    acknowledged
                )
            )

            resetActionForm()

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

            !isResolutionAction(operation.actionType)

        ) {
            return
        }

        operationLock.current = true

        setSending(true)

        setFeedback(null)

        void executeStored(operation)
    }


    function resetActionForm() {
        setReason("")
        setAcknowledged(false)
        setUnblockMode("keep")
        setAdditionalAttemptsInput("6")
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


    const availableActions = observation
        ? RESOLUTION_ACTIONS.filter(action =>
            isPrintJobActionAllowed(
                observation.state.expected_status,
                action
            )
        )
        : []

    const selectedAction =
        actionChoice !== null &&
        availableActions.includes(actionChoice)
            ? actionChoice
            : availableActions[0] ?? null

    const actionText = selectedAction !== null
        ? RESOLUTION_TEXT[selectedAction]
        : null

    const canStartAction =
        observation !== null &&
        pendingView.kind === "ready" &&
        operations.length === 0 &&
        selectedAction !== null

    const reasonValid =
        reason.trim().length > 0 &&
        Array.from(reason.trim()).length <= 1000

    const parsedAdditionalAttempts =
        Number(additionalAttemptsInput)

    const additionalAttemptsValid =
        /^\d+$/.test(additionalAttemptsInput) &&
        Number.isSafeInteger(parsedAdditionalAttempts) &&
        parsedAdditionalAttempts >= 1 &&
        parsedAdditionalAttempts <= 20

    const requiresAdditionalAttempts =
        selectedAction === PrintJobActionType.RETRY_FAILED ||
        selectedAction === PrintJobActionType.RETRY_UNCERTAIN ||
        (
            selectedAction === PrintJobActionType.UNBLOCK &&
            unblockMode === "new"
        )

    const actionParametersValid =
        !requiresAdditionalAttempts ||
        additionalAttemptsValid

    const additionalAttempts =
        requiresAdditionalAttempts
            ? parsedAdditionalAttempts
            : null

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
                                Solicitud: {
                                    isResolutionAction(operation.actionType)
                                        ? RESOLUTION_TEXT[operation.actionType].title
                                        : PRINT_JOB_ACTION_LABELS[operation.actionType]
                                }
                            </strong>

                            <p className="print-job-actions__reason">
                                Motivo: {operation.request.reason}
                            </p>

                            {"additional_attempts" in operation.request && (

                                <p className="print-job-actions__reason">

                                    {operation.request.additional_attempts === null
                                        ? "Presupuesto: conservar los intentos restantes."
                                        : `Intentos autorizados para el nuevo ciclo: ${operation.request.additional_attempts}`}

                                </p>

                            )}

                            {"duplicate_risk_acknowledged" in operation.request &&
                                operation.request.duplicate_risk_acknowledged === true && (

                                    <p className="print-jobs__warning">
                                        La solicitud original reconoce expresamente
                                        el riesgo de impresión duplicada.
                                    </p>

                                )
                            }

                            <p className="print-job-actions__reason">
                                UUID: {operation.request.operation_id}
                            </p>

                            {isResolutionAction(operation.actionType) ? (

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
                                        {RESOLUTION_TEXT[operation.actionType].recoveryLabel}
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


            {canStartAction && actionText && selectedAction && (
                <form
                    className="print-job-resolution__form"
                    onSubmit={submitAction}
                >
                    {availableActions.length > 1 && (
                        <label>
                            Acción administrativa
                            <select
                                value={selectedAction}
                                disabled={busy}
                                onChange={event => {

                                    const action = availableActions.find(
                                        candidate =>
                                            candidate === event.target.value
                                    )

                                    if (!action || action === selectedAction) {
                                        return
                                    }

                                    setActionChoice(action)

                                    resetActionForm()
                                }}
                            >

                                {availableActions.map(action => (

                                    <option
                                        key={action}
                                        value={action}
                                    >
                                        {RESOLUTION_TEXT[action].title}
                                    </option>

                                ))}

                            </select>

                        </label>

                    )}

                    <p>
                        {actionText.description}
                    </p>

                    <p className={
                        selectedAction === PrintJobActionType.DISCARD ||
                        selectedAction === PrintJobActionType.RETRY_UNCERTAIN
                            ? "print-jobs__warning"
                            : "print-jobs__notice"
                    }>
                        {actionText.notice}
                    </p>

                    {selectedAction === PrintJobActionType.UNBLOCK && (

                        <>

                            <label>

                                Presupuesto de intentos

                                <select
                                    value={unblockMode}
                                    disabled={busy}
                                    onChange={event => {

                                        const mode = event.target.value

                                        if (mode !== "keep" && mode !== "new") {
                                            return
                                        }

                                        setUnblockMode(mode)

                                        setAdditionalAttemptsInput("6")

                                        setAcknowledged(false)
                                    }}
                                >

                                    <option value="keep">
                                        Conservar los intentos restantes
                                    </option>

                                    <option value="new">
                                        Autorizar un nuevo ciclo
                                    </option>

                                </select>

                            </label>

                            <p className="print-jobs__notice">

                                {unblockMode === "keep"
                                    ? "El trabajo debe disponer de intentos restantes."
                                    : "Los intentos acumulados se conservarán y se autorizará un nuevo presupuesto de reintentos."}

                            </p>

                        </>

                    )}

                    {requiresAdditionalAttempts && (
                        <label>
                            Intentos autorizados para el nuevo ciclo
                            <input
                                type="number"
                                min={1}
                                max={20}
                                step={1}
                                required
                                disabled={busy}
                                value={additionalAttemptsInput}
                                onChange={event => {
                                    setAdditionalAttemptsInput(
                                        event.target.value
                                    )
                                    setAcknowledged(false)
                                }}
                            />
                            {!additionalAttemptsValid && (
                                <small className="print-jobs__warning">
                                    Ingresa un número entero entre 1 y 20.
                                </small>
                            )}
                        </label>
                    )}

                    <label>

                        {actionText.reasonLabel}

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
                            checked={acknowledged}
                            disabled={busy}
                            onChange={event =>
                                setAcknowledged(event.target.checked)
                            }
                        />

                        {actionText.acknowledgement}

                    </label>

                    <button
                        type="submit"
                        className="btn btn-primary"
                        disabled={
                            busy ||
                            !acknowledged ||
                            !reasonValid ||
                            !actionParametersValid
                        }
                    >
                        {actionText.title}
                    </button>

                </form>

            )}

            {observation &&
                pendingView.kind === "ready" &&
                operations.length === 0 &&
                !canStartAction && (
                    <p className="print-jobs__notice">
                        No hay acciones administrativas disponibles
                        en este panel para el estado observado.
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