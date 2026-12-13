from dataclasses import dataclass

from datetime import datetime

from uuid import UUID

from sqlalchemy import select, func

from sqlalchemy.orm import Session

from app.models.print_job import PrintJob

from app.models.enums import PrintJobStatus

from app.domain.errors.base import DomainError

from app.domain.errors.error_codes import ErrorCode


# -------------------------------------------------------
# Instantánea de una reserva activa
# -------------------------------------------------------

@dataclass(frozen=True, slots=True)
class ProcessingReservation:

    job_id: int

    restaurant_id: int

    printer_id: int

    worker_id: str

    claim_token: UUID

    started_at: datetime

    attempts: int

    max_attempts: int


# -------------------------------------------------------
# Servicio de recuperación
# -------------------------------------------------------

class PrintRecoveryService:

    """
    Identifica reservas de impresión y permite recuperar
    aquellas cuyo propietario ha dejado de ejecutarse.

    IMPORTANTE:

    La ausencia de actividad o la antigüedad de una
    reserva no demuestran que su propietario haya muerto.

    La recuperación requiere que el invocador haya
    garantizado previamente la detención del propietario.

    No realiza operaciones TCP.
    No autoriza reimpresiones.
    No realiza commit ni rollback.
    """

    def __init__(
        self,
        db: Session,
    ) -> None:

        self.db = db

    # ---------------------------------------------------
    # Obtener reservas existentes
    # ---------------------------------------------------

    def list_processing(
        self,
        restaurant_id: int | None = None,
    ) -> list[ProcessingReservation]:

        stmt = (
            select(PrintJob)
            .where(
                PrintJob.status
                == PrintJobStatus.PROCESSING
            )
            .order_by(
                PrintJob.started_at,
                PrintJob.id,
            )
            .execution_options(
                populate_existing=True
            )
        )

        if restaurant_id is not None:

            stmt = stmt.where(
                PrintJob.restaurant_id
                == restaurant_id
            )

        jobs = (
            self.db.execute(stmt)
            .scalars()
            .all()
        )

        reservations = []

        for job in jobs:

            if (
                job.worker_id is None
                or job.claim_token is None
                or job.started_at is None
            ):

                raise RuntimeError(
                    "Invalid processing reservation: "
                    f"job_id={job.id}"
                )

            reservations.append(
                ProcessingReservation(
                    job_id=job.id,

                    restaurant_id=job.restaurant_id,

                    printer_id=job.printer_id,

                    worker_id=job.worker_id,

                    claim_token=job.claim_token,

                    started_at=job.started_at,

                    attempts=job.attempts,

                    max_attempts=job.max_attempts,
                )
            )

        return reservations

    # ---------------------------------------------------
    # Recuperar una reserva abandonada
    # ---------------------------------------------------

    def recover_abandoned(
        self,
        reservation: ProcessingReservation,
    ) -> None:

        """
        Transición conservadora:

            PROCESSING -> UNCERTAIN

        PRECONDICIÓN EXTERNA:

        El propietario original de la reserva ya no
        puede ejecutar operaciones de impresión.

        Este método verifica la identidad de la reserva,
        pero no puede verificar por sí mismo que el
        proceso propietario haya terminado.
        """

        stmt = (
            select(PrintJob)
            .where(
                PrintJob.id
                == reservation.job_id,

                PrintJob.restaurant_id
                == reservation.restaurant_id,

                PrintJob.printer_id
                == reservation.printer_id,

                PrintJob.status
                == PrintJobStatus.PROCESSING,

                PrintJob.worker_id
                == reservation.worker_id,

                PrintJob.claim_token
                == reservation.claim_token,

                PrintJob.started_at
                == reservation.started_at,

                PrintJob.attempts
                == reservation.attempts,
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
                "Print reservation changed "
                "before recovery",

                code=(
                    ErrorCode
                    .PRINT_JOB_RECOVERY_CONFLICT
                ),

                context={
                    "job_id": reservation.job_id,
                },
            )

        now = self.db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

        # Conservar información del propietario
        # original antes de limpiar la reserva.

        previous_worker = job.worker_id

        previous_token = job.claim_token

        previous_started_at = job.started_at

        job.status = PrintJobStatus.UNCERTAIN

        job.finished_at = now

        job.last_error_code = (
            ErrorCode.PRINT_JOB_ABANDONED.value
        )

        job.last_error = (
            "Abandoned print reservation recovered. "
            "Physical delivery cannot be determined. "
            f"Previous worker={previous_worker}; "
            f"claim_token={previous_token}; "
            f"started_at={previous_started_at}; "
            f"attempt={job.attempts}."
        )[:2000]

        # Liberar la propiedad de la reserva.

        job.worker_id = None

        job.claim_token = None

        # No modificar attempts.
        # No modificar started_at.
        # No modificar payload.
        # No modificar operation_id.
        # No modificar next_attempt_at.
        # No establecer sent_at.

        self.db.flush()