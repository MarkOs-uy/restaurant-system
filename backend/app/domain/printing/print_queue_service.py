from datetime import datetime, timezone, timedelta

from uuid import uuid4, UUID

from sqlalchemy import select, exists, func
from sqlalchemy.orm import Session, aliased

from pydantic import ValidationError

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode
from app.domain.printing.print_job_policy import (
    RESOLVED_JOB_STATUSES,
    CLAIMABLE_JOB_STATUSES,
)

from app.models.enums import PrintJobStatus
from app.models.print_job import PrintJob
from app.models.printer import Printer

from app.schemas.kitchen_ticket import KitchenTicketData

from .print_job_claim import PrintJobClaim

class PrintQueueService:

    """
    Servicio interno encargado de administrar
    la cola persistente de impresión.

    Responsabilidades:

    - Seleccionar trabajos disponibles.
    - Mantener el orden FIFO por impresora.
    - Reservar trabajos de manera atómica.
    - Validar la propiedad de las reservas.
    - Administrar las transiciones de procesamiento.
    - Programar reintentos persistentes.

    No realiza operaciones TCP.

    El commit y el rollback pertenecen al
    propietario de la sesión.
    """

    BASE_RETRY_DELAY = 1

    MAX_RETRY_DELAY = 60

    ELIGIBLE_STATUSES = CLAIMABLE_JOB_STATUSES

    RESOLVED_STATUSES = RESOLVED_JOB_STATUSES

    def __init__(self, db: Session) -> None:

        self.db = db

    # -------------------------------------------------------
    # Obtener fecha y hora desde PostgreSQL
    # -------------------------------------------------------

    def _now(self) -> datetime:

        return self.db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

    # -------------------------------------------------------
    # Seleccionar y bloquear una impresora disponible
    # -------------------------------------------------------

    def _lock_next_printer(
        self,
        excluded_ids: set[int],
    ) -> Printer | None:

        candidate = aliased(PrintJob)

        older = aliased(PrintJob)

        processing = aliased(PrintJob)

        # Existe un trabajo anterior no resuelto
        # para la misma impresora.

        older_unresolved = exists(
            select(older.id)
            .where(
                older.printer_id
                == candidate.printer_id,

                older.restaurant_id
                == candidate.restaurant_id,

                older.id < candidate.id,

                older.status.not_in(
                    self.RESOLVED_STATUSES
                ),
            )
            .correlate(candidate)
        )

        # Existe algún trabajo PROCESSING
        # para la misma impresora.

        printer_busy = exists(
            select(processing.id)
            .where(
                processing.printer_id == Printer.id,

                processing.restaurant_id
                == Printer.restaurant_id,

                processing.status
                == PrintJobStatus.PROCESSING,
            )
            .correlate(Printer)
        )

        # Seleccionar el trabajo elegible más antiguo
        # de cada impresora.

        stmt = (
            select(Printer)
            .join(
                candidate,
                (
                    candidate.printer_id == Printer.id
                )
                & (
                    candidate.restaurant_id
                    == Printer.restaurant_id
                ),
            )
            .where(
                candidate.status.in_(
                    self.ELIGIBLE_STATUSES
                ),

                candidate.next_attempt_at
                <= func.clock_timestamp(),

                ~older_unresolved,

                ~printer_busy,
            )
        )

        if excluded_ids:

            stmt = stmt.where(
                Printer.id.not_in(excluded_ids)
            )

        stmt = (
            stmt
            .order_by(candidate.id)
            .limit(1)
            .execution_options(
                populate_existing=True
            )
            .with_for_update(
                of=Printer,
                skip_locked=True,
            )
        )

        return (
            self.db.execute(stmt)
            .scalars()
            .first()
        )

    # -------------------------------------------------------
    # Obtener primer trabajo no resuelto de una impresora
    # -------------------------------------------------------

    def _get_queue_head(
        self,
        printer: Printer,
    ) -> PrintJob | None:

        stmt = (
            select(PrintJob)
            .where(
                PrintJob.restaurant_id
                == printer.restaurant_id,

                PrintJob.printer_id == printer.id,

                PrintJob.status.not_in(
                    self.RESOLVED_STATUSES
                ),
            )
            .order_by(PrintJob.id)
            .limit(1)
            .execution_options(
                populate_existing=True
            )
            .with_for_update()
        )

        return (
            self.db.execute(stmt)
            .scalar_one_or_none()
        )

    # -------------------------------------------------------
    # Verificar si la impresora tiene una reserva activa
    # -------------------------------------------------------

    def _printer_is_busy(
        self,
        printer: Printer,
    ) -> bool:

        stmt = select(
            exists().where(
                PrintJob.restaurant_id
                == printer.restaurant_id,

                PrintJob.printer_id == printer.id,

                PrintJob.status
                == PrintJobStatus.PROCESSING,
            )
        )

        return bool(
            self.db.execute(stmt).scalar_one()
        )

    # -------------------------------------------------------
    # Reconstruir y validar instantánea persistida
    # -------------------------------------------------------

    @staticmethod
    def _load_ticket(
        job: PrintJob,
    ) -> KitchenTicketData:

        ticket = KitchenTicketData.model_validate(
            job.payload
        )

        if (
            ticket.restaurant_id != job.restaurant_id
            or ticket.order_id != job.order_id
            or ticket.station_id != job.station_id
            or ticket.ticket_type != job.ticket_type
        ):

            raise ValueError(
                "Print job payload does not match job"
            )

        if (
            job.reprint_of_id is None
            and ticket.sent_by_id != job.requested_by_id
        ):

            raise ValueError(
                "Print job requester does not match payload"
            )

        item_ids = [
            item.order_item_id
            for item in ticket.items
        ]

        if len(item_ids) != len(set(item_ids)):

            raise ValueError(
                "Duplicated order items in print payload"
            )

        return ticket

    # -------------------------------------------------------
    # Limpiar información de una reserva
    # -------------------------------------------------------

    @staticmethod
    def _clear_claim(
        job: PrintJob,
    ) -> None:

        job.worker_id = None

        job.claim_token = None

    # -------------------------------------------------------
    # Reservar próximo trabajo disponible
    # -------------------------------------------------------

    def claim_next(
        self,
        worker_id: str,
    ) -> PrintJobClaim | None:

        if not worker_id.strip():

            raise ValueError(
                "Worker ID cannot be empty"
            )

        if len(worker_id) > 100:

            raise ValueError(
                "Worker ID is too long"
            )

        excluded_ids: set[int] = set()

        while True:

            # ------------------------------------------------
            # Bloquear una impresora disponible
            # ------------------------------------------------

            printer = self._lock_next_printer(
                excluded_ids
            )

            if printer is None:

                return None

            excluded_ids.add(printer.id)

            # ------------------------------------------------
            # Revalidar configuración y estado de la cola
            # ------------------------------------------------

            if self._printer_is_busy(printer):

                continue

            job = self._get_queue_head(printer)

            if job is None:

                continue

            if job.status not in self.ELIGIBLE_STATUSES:

                continue

            now = self._now()

            if job.next_attempt_at > now:

                continue

            # ------------------------------------------------
            # Impresora administrativamente inactiva
            # ------------------------------------------------

            if not printer.active:

                job.status = PrintJobStatus.BLOCKED

                job.last_error_code = (
                    ErrorCode.PRINTER_INACTIVE.value
                )

                job.last_error = "Printer is inactive"

                self.db.flush()

                continue

            # ------------------------------------------------
            # Verificar límite de intentos
            # ------------------------------------------------

            if job.attempts >= job.max_attempts:

                job.status = PrintJobStatus.FAILED

                job.finished_at = now

                job.last_error_code = (
                    ErrorCode.PRINT_JOB_ATTEMPTS_EXHAUSTED.value
                )

                job.last_error = (
                    "Maximum print attempts reached"
                )

                self.db.flush()

                continue

            # ------------------------------------------------
            # Validar instantánea antes de reservar
            # ------------------------------------------------

            try:

                ticket = self._load_ticket(job)

            except (ValidationError, ValueError) as exc:

                job.status = PrintJobStatus.FAILED

                job.finished_at = now

                job.last_error_code = (
                    ErrorCode.PRINT_JOB_INVALID_PAYLOAD.value
                )

                job.last_error = str(exc)[:2000]

                self.db.flush()

                continue

            # ------------------------------------------------
            # Crear reserva
            # ------------------------------------------------

            token = uuid4()

            job.status = PrintJobStatus.PROCESSING

            job.worker_id = worker_id

            job.claim_token = token

            job.started_at = now

            job.finished_at = None

            job.attempts += 1

            self.db.flush()

            # ------------------------------------------------
            # Devolver datos independientes del ORM
            # ------------------------------------------------

            return PrintJobClaim(
                job_id=job.id,

                restaurant_id=job.restaurant_id,

                printer_id=job.printer_id,

                station_id=job.station_id,

                order_id=job.order_id,

                worker_id=worker_id,

                claim_token=token,

                attempt=job.attempts,

                max_attempts=job.max_attempts,

                ticket=ticket,

                reprint=(
                    job.reprint_of_id is not None
                ),

                authorized_resend=job.authorized_resend,
            )

    # -------------------------------------------------------
    # Obtener y bloquear trabajo reservado
    # -------------------------------------------------------

    def _get_claimed_job(
        self,
        claim: PrintJobClaim,
    ) -> PrintJob:

        stmt = (
            select(PrintJob)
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
            .execution_options(
                populate_existing=True
            )
            .with_for_update()
        )

        job = (
            self.db.execute(stmt)
            .scalar_one_or_none()
        )

        if job is None:

            raise DomainError(
                "Print job claim is no longer valid",

                code=ErrorCode.PRINT_JOB_CLAIM_LOST,

                context={
                    "job_id": claim.job_id,
                },
            )

        return job


    # -------------------------------------------------------
    # Calcular demora del ciclo actual de reintentos
    # -------------------------------------------------------

    def _calculate_retry_delay(
        self,
        job: PrintJob,
    ) -> int:

        cycle_attempts = (
            job.attempts
            - job.retry_cycle_start_attempt
        )

        if cycle_attempts < 1:

            raise RuntimeError(
                "Invalid retry cycle attempt count"
            )

        # Limitar el exponente antes de calcular
        # la potencia para evitar valores enormes.

        exponent = min(
            cycle_attempts - 1,
            self.MAX_RETRY_DELAY.bit_length(),
        )

        return min(
            self.BASE_RETRY_DELAY * (2 ** exponent),
            self.MAX_RETRY_DELAY,
        )



    # -------------------------------------------------------
    # Confirmar envío exitoso
    # -------------------------------------------------------

    def mark_sent(
        self,
        claim: PrintJobClaim,
    ) -> None:

        job = self._get_claimed_job(claim)

        now = self._now()

        job.status = PrintJobStatus.SENT

        job.sent_at = now

        job.finished_at = now

        job.last_error_code = None

        job.last_error = None

        self._clear_claim(job)

        self.db.flush()


    # -------------------------------------------------------
    # Programar reintento seguro
    # -------------------------------------------------------

    def schedule_retry(
        self,
        claim: PrintJobClaim,
        error_code: str,
        error_message: str,
    ) -> PrintJobStatus:

        """
        Utilizar exclusivamente cuando sabemos que
        no se inició el envío de datos a la impresora.
        """

        job = self._get_claimed_job(claim)

        now = self._now()

        job.last_error_code = error_code[:100]

        job.last_error = error_message[:2000]

        if job.attempts >= job.max_attempts:

            job.status = PrintJobStatus.FAILED

            job.finished_at = now

        else:

            delay = self._calculate_retry_delay(job)

            job.status = PrintJobStatus.RETRY_WAIT

            job.next_attempt_at = (
                now + timedelta(seconds=delay)
            )

            job.finished_at = None

        self._clear_claim(job)

        self.db.flush()

        return job.status

    # -------------------------------------------------------
    # Registrar fallo definitivo
    # -------------------------------------------------------

    def mark_failed(
        self,
        claim: PrintJobClaim,
        error_code: str,
        error_message: str,
    ) -> None:

        job = self._get_claimed_job(claim)

        job.status = PrintJobStatus.FAILED

        job.finished_at = self._now()

        job.last_error_code = error_code[:100]

        job.last_error = error_message[:2000]

        self._clear_claim(job)

        self.db.flush()

    # -------------------------------------------------------
    # Registrar envío incierto
    # -------------------------------------------------------

    def mark_uncertain(
        self,
        claim: PrintJobClaim,
        error_code: str,
        error_message: str,
    ) -> None:

        job = self._get_claimed_job(claim)

        job.status = PrintJobStatus.UNCERTAIN

        job.finished_at = self._now()

        job.last_error_code = error_code[:100]

        job.last_error = error_message[:2000]

        self._clear_claim(job)

        self.db.flush()

    # -------------------------------------------------------
    # Bloquear por motivos administrativos
    # -------------------------------------------------------

    def mark_blocked(
        self,
        claim: PrintJobClaim,
        error_code: str,
        error_message: str,
    ) -> None:

        """
        Utilizar cuando se detecta una condición
        administrativa antes de transmitir datos.
        """

        job = self._get_claimed_job(claim)

        job.status = PrintJobStatus.BLOCKED

        job.finished_at = None

        job.last_error_code = error_code[:100]

        job.last_error = error_message[:2000]

        self._clear_claim(job)

        self.db.flush()

    # -------------------------------------------------------
    # Aplazar sin consumir un intento de impresión
    # -------------------------------------------------------

    def defer_before_send(
        self,
        claim: PrintJobClaim,
        error_code: ErrorCode,
        error_message: str,
        delay_seconds: int = 2,
    ) -> None:

        """
        Solo utilizar cuando se garantiza que no
        se inició una transmisión a la impresora.
        """

        allowed_codes = {

            ErrorCode.PRINTER_BUSY,

            ErrorCode.PRINT_JOB_DATABASE_UNAVAILABLE,
        }

        if error_code not in allowed_codes:

            raise ValueError(
                "Unsupported print deferral reason"
            )

        if not 1 <= delay_seconds <= 60:

            raise ValueError(
                "Invalid print deferral delay"
            )

        job = self._get_claimed_job(claim)

        now = self._now()

        if job.attempts < 1:

            raise RuntimeError(
                "Invalid attempt count for deferral"
            )

        job.attempts -= 1

        job.status = PrintJobStatus.RETRY_WAIT

        job.next_attempt_at = (
            now + timedelta(seconds=delay_seconds)
        )

        job.finished_at = None

        job.last_error_code = error_code.value

        job.last_error = error_message[:2000]

        self._clear_claim(job)

        self.db.flush()

    # -------------------------------------------------------
    # Aplazar por contención física
    # -------------------------------------------------------

    def defer_busy(
        self,
        claim: PrintJobClaim,
        error_message: str,
    ) -> None:

        self.defer_before_send(
            claim=claim,
            error_code=ErrorCode.PRINTER_BUSY,
            error_message=error_message,
            delay_seconds=1,
        )