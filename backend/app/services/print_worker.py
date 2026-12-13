import logging
import uuid

from threading import Event

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as DatabaseTimeoutError

from app.db.session import PrintSessionLocal

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode

from app.models.enums import PrintJobStatus
from app.models.printer import Printer
from app.models.print_job import PrintJob

from app.domain.printing.print_queue_service import (
    PrintQueueService,
)

from app.domain.printing.print_job_claim import (
    PrintJobClaim,
)

from app.domain.printing.print_job_result import (
    PrintJobResult,
)

from app.infrastructure.printing.printer_driver import (
    PrinterDriver,
)

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.print_document import (
    PrintDocument,
)

from app.infrastructure.printing.command_formatter import (
    CommandFormatter,
)

from app.infrastructure.printing.exceptions import (
    PrinterConfigurationError,
    PrinterConnectionError,
    PrinterSendError,
    PrinterUnsupportedDriverError,
    PrinterNetworkPolicyError,
    PrinterBusyError,
    PrinterLockError,
)

from app.infrastructure.printing.resend_notice import (
    add_authorized_resend_notice,
)

from app.services.print_worker_monitor import (
    PrintWorkerMonitor,
)

logger = logging.getLogger("app.print_worker")


class PrintWorker:

    """
    Trabajador síncrono encargado de procesar
    la cola persistente de impresión.

    Responsabilidades:

    - Reservar trabajos pendientes.
    - Preparar documentos y drivers.
    - Ejecutar un intento de impresión.
    - Clasificar el resultado.
    - Persistir el resultado.
    - Permitir un apagado ordenado.

    No modifica pedidos ni genera comandas.
    """

    POLL_INTERVAL = 0.5

    ERROR_POLL_INTERVAL = 2.0

    def __init__(
        self,
        printer_factory: PrinterFactory,
        worker_id: str | None = None,
        timezone_name: str = "America/Montevideo",
        session_factory=PrintSessionLocal,
    ) -> None:

        self.printer_factory = printer_factory

        self.worker_id = (
            worker_id
            or f"print-worker-{uuid.uuid4()}"
        )

        self.timezone_name = timezone_name

        self.session_factory = session_factory

        self._stop_event = Event()

        self.monitor = PrintWorkerMonitor(
            worker_id=self.worker_id,
        )

        self._pending_result: (
            tuple[PrintJobClaim, PrintJobResult] | None
        ) = None

    # -------------------------------------------------------
    # Solicitar detención
    # -------------------------------------------------------

    def stop(self) -> None:

        logger.info(
            "Stopping PrintWorker id=%s",
            self.worker_id,
        )

        self._stop_event.set()

    # -------------------------------------------------------
    # Reservar y confirmar próximo trabajo
    # -------------------------------------------------------

    def _claim_next(self) -> PrintJobClaim | None:

        with self.session_factory.begin() as db:

            queue = PrintQueueService(db)

            return queue.claim_next(
                worker_id=self.worker_id
            )

    # -------------------------------------------------------
    # Preparar driver y documento
    # -------------------------------------------------------

    def _prepare_print(
        self,
        claim: PrintJobClaim,
    ) -> tuple[PrinterDriver, PrintDocument]:

        with self.session_factory() as db:

            # Verificar que todavía somos propietarios
            # de la reserva.

            stmt = (
                select(PrintJob.id)
                .where(
                    PrintJob.id == claim.job_id,

                    PrintJob.restaurant_id
                    == claim.restaurant_id,

                    PrintJob.printer_id
                    == claim.printer_id,

                    PrintJob.status
                    == PrintJobStatus.PROCESSING,

                    PrintJob.worker_id
                    == claim.worker_id,

                    PrintJob.claim_token
                    == claim.claim_token,
                )
            )

            valid_claim = (
                db.execute(stmt)
                .scalar_one_or_none()
            )

            if valid_claim is None:

                raise DomainError(
                    "Print job claim is no longer valid",
                    code=ErrorCode.PRINT_JOB_CLAIM_LOST,
                )

            # Recuperar configuración actual
            # de la impresora.

            stmt = (
                select(Printer)
                .where(
                    Printer.id == claim.printer_id,

                    Printer.restaurant_id
                    == claim.restaurant_id,
                )
            )

            printer = (
                db.execute(stmt)
                .scalar_one_or_none()
            )

            if printer is None:

                raise DomainError(
                    "Printer not found",
                    code=ErrorCode.PRINTER_NOT_FOUND,
                )

            if not printer.active:

                raise DomainError(
                    "Printer is inactive",
                    code=ErrorCode.PRINTER_INACTIVE,
                )

            # Construir driver sin conectar todavía.

            driver = self.printer_factory.create(
                printer
            )

            # Construir documento.

            formatter = CommandFormatter(
                chars_per_line=printer.chars_per_line,
                timezone_name=self.timezone_name,
            )

            document = formatter.format(
                claim.ticket,
                reprint=claim.reprint,
            )

            if claim.authorized_resend:

                document = add_authorized_resend_notice(
                    document=document,
                    chars_per_line=printer.chars_per_line,
                )

            return driver, document

    # -------------------------------------------------------
    # Construir resultado de error
    # -------------------------------------------------------

    @staticmethod
    def _error_result(
        status: PrintJobStatus,
        code: ErrorCode,
        message: str,
    ) -> PrintJobResult:

        return PrintJobResult(
            status=status,
            error_code=code.value,
            error_message=message[:2000],
        )

    # -------------------------------------------------------
    # Ejecutar un intento de procesamiento
    # -------------------------------------------------------

    def _process_claim(
        self,
        claim: PrintJobClaim,
    ) -> PrintJobResult:

        logger.info(
            "Processing print job "
            "id=%s printer=%s attempt=%s/%s",
            claim.job_id,
            claim.printer_id,
            claim.attempt,
            claim.max_attempts,
        )

        # ===================================================
        # FASE 1: PREPARACIÓN
        #
        # Todavía no se realizó ninguna transmisión TCP.
        # ===================================================
        self.monitor.progress(
            phase="preparing",
            job_id=claim.job_id,
        )
        try:

            driver, document = self._prepare_print(
                claim
            )

        except DomainError as exc:

            if exc.code == ErrorCode.PRINT_JOB_CLAIM_LOST:

                # No tenemos derecho a modificar ni
                # imprimir este trabajo.

                raise

            if exc.code == ErrorCode.PRINTER_INACTIVE:

                return self._error_result(
                    PrintJobStatus.BLOCKED,
                    ErrorCode.PRINTER_INACTIVE,
                    exc.message,
                )

            if exc.code == ErrorCode.PRINTER_NOT_FOUND:

                return self._error_result(
                    PrintJobStatus.FAILED,
                    ErrorCode.PRINTER_NOT_FOUND,
                    exc.message,
                )

            logger.exception(
                "Unexpected domain error preparing job=%s",
                claim.job_id,
            )

            return self._error_result(
                PrintJobStatus.FAILED,
                ErrorCode.PRINT_JOB_PROCESSING_ERROR,
                exc.message,
            )

        except PrinterConfigurationError as exc:

            return self._error_result(
                PrintJobStatus.BLOCKED,
                ErrorCode.PRINTER_INVALID_CONFIGURATION,
                str(exc),
            )

        except PrinterNetworkPolicyError as exc:

            return self._error_result(
                PrintJobStatus.BLOCKED,
                ErrorCode.PRINTER_HOST_NOT_ALLOWED,
                str(exc),
            )

        except PrinterUnsupportedDriverError as exc:

            return self._error_result(
                PrintJobStatus.BLOCKED,
                ErrorCode.PRINTER_UNSUPPORTED_DRIVER,
                str(exc),
            )

        except (OperationalError, DatabaseTimeoutError) as exc:

            logger.warning(
                "Database unavailable preparing job=%s",
                claim.job_id,
                exc_info=True,
            )

            return self._error_result(
                PrintJobStatus.RETRY_WAIT,
                ErrorCode.PRINT_JOB_DATABASE_UNAVAILABLE,
                "Database temporarily unavailable before printing",
            )

        except PrinterLockError as exc:

            logger.error(
                "Printer lock configuration failed job=%s",
                claim.job_id,
                exc_info=True,
            )

            return self._error_result(
                PrintJobStatus.BLOCKED,
                ErrorCode.PRINTER_LOCK_FAILED,
                str(exc),
            )


        except Exception as exc:

            logger.exception(
                "Unexpected preparation error job=%s",
                claim.job_id,
            )

            return self._error_result(
                PrintJobStatus.FAILED,
                ErrorCode.PRINT_JOB_PROCESSING_ERROR,
                str(exc),
            )

        # ===================================================
        # FASE 2: TRANSMISIÓN
        #
        # No existe una sesión SQLAlchemy abierta
        # perteneciente a la preparación.
        # ===================================================
        self.monitor.progress(
            phase="transmitting",
            job_id=claim.job_id,
        )
        try:

            driver.print_document(
                document,
                cut=True,
            )

        except PrinterConnectionError as exc:

            return self._error_result(
                PrintJobStatus.RETRY_WAIT,
                ErrorCode.PRINTER_CONNECTION_FAILED,
                str(exc),
            )

        except PrinterSendError as exc:

            return self._error_result(
                PrintJobStatus.UNCERTAIN,
                ErrorCode.PRINTER_PRINT_FAILED,
                str(exc),
            )

        except PrinterBusyError as exc:

            logger.info(
                "Physical printer busy job=%s printer=%s",
                claim.job_id,
                claim.printer_id,
            )

            return self._error_result(
                PrintJobStatus.RETRY_WAIT,
                ErrorCode.PRINTER_BUSY,
                str(exc),
            )

        except PrinterLockError as exc:

            logger.error(
                "Physical printer lock failed job=%s",
                claim.job_id,
                exc_info=True,
            )

            return self._error_result(
                PrintJobStatus.BLOCKED,
                ErrorCode.PRINTER_LOCK_FAILED,
                str(exc),
            )

        except Exception as exc:

            logger.exception(
                "Unexpected transmission error job=%s",
                claim.job_id,
            )

            return self._error_result(
                PrintJobStatus.UNCERTAIN,
                ErrorCode.PRINT_JOB_DELIVERY_UNCERTAIN,
                str(exc),
            )

        # El driver terminó sin excepciones.
        # Esto no confirma la impresión física.

        return PrintJobResult(
            status=PrintJobStatus.SENT,
        )

    # -------------------------------------------------------
    # Persistir resultado del procesamiento
    # -------------------------------------------------------

    def _persist_result(
        self,
        claim: PrintJobClaim,
        result: PrintJobResult,
    ) -> None:

        with self.session_factory.begin() as db:

            queue = PrintQueueService(db)

            error_code = (
                result.error_code or ""
            )

            error_message = (
                result.error_message or ""
            )

            match result.status:

                case PrintJobStatus.SENT:

                    queue.mark_sent(claim)

                case PrintJobStatus.RETRY_WAIT:

                    if error_code == ErrorCode.PRINTER_BUSY.value:

                        queue.defer_busy(
                            claim,
                            error_message,
                        )

                    elif (
                        error_code
                        == ErrorCode.PRINT_JOB_DATABASE_UNAVAILABLE.value
                    ):

                        queue.defer_before_send(
                            claim=claim,
                            error_code=(
                                ErrorCode
                                .PRINT_JOB_DATABASE_UNAVAILABLE
                            ),
                            error_message=error_message,
                            delay_seconds=2,
                        )

                    else:

                        queue.schedule_retry(
                            claim,
                            error_code,
                            error_message,
                        )

                case PrintJobStatus.FAILED:

                    queue.mark_failed(
                        claim,
                        error_code,
                        error_message,
                    )

                case PrintJobStatus.UNCERTAIN:

                    queue.mark_uncertain(
                        claim,
                        error_code,
                        error_message,
                    )

                case PrintJobStatus.BLOCKED:

                    queue.mark_blocked(
                        claim,
                        error_code,
                        error_message,
                    )

                case _:

                    raise ValueError(
                        "Unsupported print result: "
                        f"{result.status}"
                    )

        # Llegamos aquí solamente después del commit.

        logger.info(
            "Print result persisted "
            "job=%s outcome=%s attempt=%s",
            claim.job_id,
            result.status.value,
            claim.attempt,
        )

    # -------------------------------------------------------
    # Persistir resultado pendiente en memoria
    # -------------------------------------------------------

    def _flush_pending_result(self) -> None:

        if self._pending_result is None:

            return

        claim, result = self._pending_result

        self.monitor.progress(
            phase="persisting",
            job_id=claim.job_id,
            pending_result=True,
        )

        try:

            self._persist_result(
                claim,
                result,
            )

        except DomainError as exc:

            if exc.code != ErrorCode.PRINT_JOB_CLAIM_LOST:

                raise

            # La reserva ya no es válida.
            #
            # Puede ocurrir, entre otras causas, si el
            # commit anterior se confirmó en PostgreSQL,
            # pero perdimos la respuesta de la conexión.

            logger.warning(
                "Could not apply pending result: "
                "claim lost job=%s outcome=%s",
                claim.job_id,
                result.status.value,
            )

        # Si hubo otro error de persistencia,
        # la excepción se propaga antes de llegar aquí.
        # El resultado se conserva para el próximo ciclo.

        self._pending_result = None

    # -------------------------------------------------------
    # Ejecutar un ciclo de trabajo
    # -------------------------------------------------------

    def run_once(self) -> bool:

        """
        True: hubo actividad de procesamiento.
        False: no hay trabajo disponible o se
        solicitó la detención.
        """

        # Priorizar resultados todavía no persistidos.

        if self._pending_result is not None:

            self._flush_pending_result()

            return True

        # No reservar nuevos trabajos al detenerse.

        if self._stop_event.is_set():

            return False

        self.monitor.progress(
            phase="claiming"
        )

        claim = self._claim_next()

        if claim is None:

            return False

        try:

            result = self._process_claim(
                claim
            )

        except DomainError as exc:

            if exc.code == ErrorCode.PRINT_JOB_CLAIM_LOST:

                logger.warning(
                    "Skipping job with lost claim id=%s",
                    claim.job_id,
                )

                return True

            raise

        # Conservar resultado antes del commit.

        self._pending_result = (
            claim,
            result,
        )

        self._flush_pending_result()

        return True

    # -------------------------------------------------------
    # Ciclo principal del trabajador
    # -------------------------------------------------------

    def run(self) -> None:

        logger.info(
            "PrintWorker started id=%s",
            self.worker_id,
        )

        self.monitor.started()

        try:

            while not self._stop_event.is_set():

                try:

                    processed = self.run_once()

                    self.monitor.cycle_completed()

                    if not processed:

                        self._stop_event.wait(
                            self.POLL_INTERVAL
                        )

                except Exception as exc:

                    pending = self._pending_result

                    self.monitor.record_error(
                        error=exc,

                        job_id=(
                            pending[0].job_id
                            if pending is not None
                            else None
                        ),

                        pending_result=(
                            pending is not None
                        ),
                    )

                    logger.exception(
                        "PrintWorker loop error id=%s",
                        self.worker_id,
                    )

                    self._stop_event.wait(
                        self.ERROR_POLL_INTERVAL
                    )

        finally:

            # Intentar persistir el último resultado
            # antes de finalizar.
            #
            # Nunca repetir la transmisión TCP.

            if self._pending_result is not None:

                try:

                    self._flush_pending_result()

                except Exception as exc:

                    claim, result = self._pending_result

                    self.monitor.record_error(
                        error=exc,
                        job_id=claim.job_id,
                        pending_result=True,
                    )

                    logger.exception(
                        "Unpersisted print result "
                        "on shutdown job=%s outcome=%s",
                        claim.job_id,
                        result.status.value,
                    )

            self.monitor.stopped(
                pending_result=(
                    self._pending_result is not None
                )
            )

            logger.info(
                "PrintWorker stopped id=%s",
                self.worker_id,
            )