from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select, func, text
from sqlalchemy.orm import Session

from pydantic import ValidationError

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode

from app.domain.printing.print_job_policy import (
    DISCARDABLE_JOB_STATUSES,
)

from app.domain.printing.print_queue_service import (
    PrintQueueService,
)

from app.models.enums import (
    PrintJobStatus,
    PrintJobActionType,
)

from app.models.print_job import PrintJob
from app.models.print_job_action import PrintJobAction
from app.models.printer import Printer
from app.models.user import User, UserRole

from app.schemas.print_job_action import (
    PrintJobActionRequest,
    PrintJobUnblockRequest,
    PrintJobRetryRequest,
    PrintJobRetryUncertainRequest,
)


class PrintJobAdminService:

    """
    Resolución administrativa de trabajos de impresión.

    Responsabilidades:

    - Autorización.
    - Aislamiento multi-tenant.
    - Idempotencia administrativa.
    - Coordinación con PrintQueueService.
    - Validación de transiciones.
    - Auditoría persistente.

    No transmite documentos a impresoras.

    El propietario de la sesión es responsable
    del commit y del rollback.
    """

    MAX_TOTAL_ATTEMPTS = 1000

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
    # Validar administrador activo del restaurante
    # -------------------------------------------------------

    def _ensure_admin(
        self,
        restaurant_id: int,
        actor_id: int,
    ) -> User:

        stmt = (
            select(User)
            .where(
                User.restaurant_id == restaurant_id,
                User.id == actor_id,
            )
            .execution_options(
                populate_existing=True
            )
            .with_for_update(read=True)
        )

        actor = self.db.execute(
            stmt
        ).scalar_one_or_none()

        if (
            actor is None
            or not actor.active
            or actor.role != UserRole.ADMIN
        ):

            raise DomainError(
                "Active administrator required",

                code=ErrorCode.PERMISSION_DENIED,
            )

        return actor

    # -------------------------------------------------------
    # Serializar operaciones administrativas con igual UUID
    # -------------------------------------------------------

    def _lock_operation(
        self,
        restaurant_id: int,
        operation_id: UUID,
    ) -> None:

        key = (
            "marcha:print-job-action:"
            f"{restaurant_id}:{operation_id}"
        )

        self.db.execute(
            text(
                """
                SELECT pg_advisory_xact_lock(
                    hashtextextended(:operation_key, 0)
                )
                """
            ),
            {
                "operation_key": key,
            },
        )

    # -------------------------------------------------------
    # Buscar operación administrativa existente
    # -------------------------------------------------------

    def _find_action(
        self,
        restaurant_id: int,
        operation_id: UUID,
    ) -> PrintJobAction | None:

        stmt = (
            select(PrintJobAction)
            .where(
                PrintJobAction.restaurant_id
                == restaurant_id,

                PrintJobAction.operation_id
                == operation_id,
            )
            .execution_options(
                populate_existing=True
            )
        )

        return self.db.execute(
            stmt
        ).scalar_one_or_none()

    # -------------------------------------------------------
    # Representación estable de la solicitud
    # -------------------------------------------------------

    @staticmethod
    def _request_data(
        request: PrintJobActionRequest,
    ) -> dict:

        data = request.model_dump(
            mode="json"
        )

        if request.expected_started_at is not None:

            data["expected_started_at"] = (
                request.expected_started_at
                .astimezone(timezone.utc)
                .isoformat()
            )

        return data

    # -------------------------------------------------------
    # Validar repetición idempotente
    # -------------------------------------------------------

    def _validate_existing_action(
        self,
        action: PrintJobAction,
        job_id: int,
        actor_id: int,
        action_type: PrintJobActionType,
        request_data: dict,
    ) -> PrintJobAction:

        if (
            action.print_job_id != job_id

            or action.actor_id != actor_id

            or action.action_type != action_type

            or action.details.get("request")
            != request_data
        ):

            raise DomainError(
                "Administrative operation "
                "identifier already used",

                code=(
                    ErrorCode
                    .PRINT_JOB_ACTION_IDEMPOTENCY_CONFLICT
                ),

                context={
                    "operation_id": str(
                        action.operation_id
                    ),
                },
            )

        return action

    # -------------------------------------------------------
    # Bloquear impresora y trabajo, en ese orden
    # -------------------------------------------------------

    def _lock_job(
        self,
        restaurant_id: int,
        job_id: int,
    ) -> tuple[Printer, PrintJob]:

        # Consultar únicamente el identificador
        # de la impresora asociada.

        printer_id = self.db.execute(
            select(PrintJob.printer_id)
            .where(
                PrintJob.restaurant_id
                == restaurant_id,

                PrintJob.id == job_id,
            )
        ).scalar_one_or_none()

        if printer_id is None:

            raise DomainError(
                "Print job not found",

                code=ErrorCode.PRINT_JOB_NOT_FOUND,

                context={
                    "job_id": job_id,
                },
            )

        # Primero bloquear Printer.

        printer = self.db.execute(
            select(Printer)
            .where(
                Printer.restaurant_id
                == restaurant_id,

                Printer.id == printer_id,
            )
            .execution_options(
                populate_existing=True
            )
            .with_for_update()
        ).scalar_one_or_none()

        if printer is None:

            raise DomainError(
                "Printer not found",

                code=ErrorCode.PRINTER_NOT_FOUND,

                context={
                    "printer_id": printer_id,
                },
            )

        # Después bloquear PrintJob.

        job = self.db.execute(
            select(PrintJob)
            .where(
                PrintJob.restaurant_id
                == restaurant_id,

                PrintJob.id == job_id,

                PrintJob.printer_id
                == printer_id,
            )
            .execution_options(
                populate_existing=True
            )
            .with_for_update()
        ).scalar_one_or_none()

        if job is None:

            raise DomainError(
                "Print job no longer available",

                code=(
                    ErrorCode
                    .PRINT_JOB_ACTION_STATE_CONFLICT
                ),

                context={
                    "job_id": job_id,
                },
            )

        return printer, job

    # -------------------------------------------------------
    # Obtener última acción administrativa del trabajo
    # -------------------------------------------------------

    def _last_action_id(
        self,
        job: PrintJob,
    ) -> int | None:

        stmt = (
            select(PrintJobAction.id)
            .where(
                PrintJobAction.restaurant_id
                == job.restaurant_id,

                PrintJobAction.print_job_id
                == job.id,
            )
            .order_by(
                PrintJobAction.id.desc()
            )
            .limit(1)
        )

        return self.db.execute(
            stmt
        ).scalar_one_or_none()

    # -------------------------------------------------------
    # Verificar estado observado por el administrador
    # -------------------------------------------------------

    def _ensure_expected_state(
        self,
        job: PrintJob,
        request: PrintJobActionRequest,
    ) -> None:

        last_action_id = self._last_action_id(
            job
        )

        if (
            job.status != request.expected_status

            or job.attempts
            != request.expected_attempts

            or job.started_at
            != request.expected_started_at

            or last_action_id
            != request.expected_last_action_id
        ):

            raise DomainError(
                "Print job changed since it "
                "was last observed",

                code=(
                    ErrorCode
                    .PRINT_JOB_ACTION_STATE_CONFLICT
                ),

                context={
                    "job_id": job.id,

                    "current_status": (
                        job.status.value
                    ),

                    "current_attempts": (
                        job.attempts
                    ),

                    "last_action_id": (
                        last_action_id
                    ),
                },
            )

    # -------------------------------------------------------
    # Validar transición administrativa
    # -------------------------------------------------------

    @staticmethod
    def _ensure_status(
        job: PrintJob,
        allowed_statuses: tuple[PrintJobStatus, ...],
    ) -> None:

        if job.status not in allowed_statuses:

            raise DomainError(
                "Invalid print job status "
                "for administrative action",

                code=ErrorCode.PRINT_JOB_INVALID_STATUS,

                context={
                    "job_id": job.id,

                    "current_status": job.status.value,

                    "allowed_statuses": [
                        status.value
                        for status in allowed_statuses
                    ],
                },
            )

    # -------------------------------------------------------
    # Verificar que el trabajo puede volver a la cola
    # -------------------------------------------------------

    @staticmethod
    def _ensure_printable(
        printer: Printer,
        job: PrintJob,
    ) -> None:

        if not printer.active:

            raise DomainError(
                "Printer is inactive",

                code=ErrorCode.PRINTER_INACTIVE,

                context={
                    "printer_id": printer.id,
                },
            )

        try:

            PrintQueueService._load_ticket(
                job
            )

        except (ValidationError, ValueError) as exc:

            raise DomainError(
                "Print job contains invalid payload",

                code=ErrorCode.PRINT_JOB_INVALID_PAYLOAD,

                context={
                    "job_id": job.id,
                },
            ) from exc

    # -------------------------------------------------------
    # Comprobar presupuesto disponible
    # -------------------------------------------------------

    @staticmethod
    def _ensure_remaining_attempts(
        job: PrintJob,
    ) -> None:

        if job.attempts >= job.max_attempts:

            raise DomainError(
                "No print attempts remaining",

                code=(
                    ErrorCode
                    .PRINT_JOB_ATTEMPTS_EXHAUSTED
                ),

                context={
                    "job_id": job.id,
                    "attempts": job.attempts,
                    "max_attempts": job.max_attempts,
                },
            )

    # -------------------------------------------------------
    # Autorizar nuevo presupuesto de intentos
    # -------------------------------------------------------

    def _authorize_retry_cycle(
        self,
        job: PrintJob,
        additional_attempts: int,
    ) -> None:

        if not 1 <= additional_attempts <= 20:

            raise ValueError(
                "Invalid additional attempts"
            )

        new_max_attempts = (
            job.attempts + additional_attempts
        )

        if new_max_attempts > self.MAX_TOTAL_ATTEMPTS:

            raise DomainError(
                "Maximum administrative print "
                "attempt budget exceeded",

                code=(
                    ErrorCode
                    .PRINT_JOB_ATTEMPTS_LIMIT_EXCEEDED
                ),

                context={
                    "job_id": job.id,

                    "maximum_total_attempts": (
                        self.MAX_TOTAL_ATTEMPTS
                    ),
                },
            )

        job.retry_cycle_start_attempt = (
            job.attempts
        )

        job.max_attempts = new_max_attempts

    # -------------------------------------------------------
    # Devolver trabajo a la cola
    # -------------------------------------------------------

    @staticmethod
    def _make_pending(
        job: PrintJob,
        now: datetime,
    ) -> None:

        job.status = PrintJobStatus.PENDING

        job.next_attempt_at = now

        job.finished_at = None

        job.sent_at = None

        job.worker_id = None

        job.claim_token = None

        job.last_error_code = None

        job.last_error = None

    # -------------------------------------------------------
    # Capturar estado antes y después de una acción
    # -------------------------------------------------------

    @staticmethod
    def _snapshot(
        job: PrintJob,
    ) -> dict:

        def serialize_datetime(value):

            if value is None:

                return None

            return value.isoformat()

        return {

            "status": job.status.value,

            "attempts": job.attempts,

            "max_attempts": job.max_attempts,

            "retry_cycle_start_attempt": (
                job.retry_cycle_start_attempt
            ),

            "authorized_resend": (
                job.authorized_resend
            ),

            "last_error_code": (
                job.last_error_code
            ),

            "last_error": job.last_error,

            "next_attempt_at": serialize_datetime(
                job.next_attempt_at
            ),

            "started_at": serialize_datetime(
                job.started_at
            ),

            "finished_at": serialize_datetime(
                job.finished_at
            ),

            "sent_at": serialize_datetime(
                job.sent_at
            ),

        }

    # -------------------------------------------------------
    # Aplicar transición administrativa
    # -------------------------------------------------------

    def _apply_action(
        self,
        printer: Printer,
        job: PrintJob,
        action_type: PrintJobActionType,
        request: PrintJobActionRequest,
        now: datetime,
    ) -> None:

        match action_type:

            # --------------------------------------------
            # DESCARTAR
            # --------------------------------------------

            case PrintJobActionType.DISCARD:

                self._ensure_status(
                    job,
                    DISCARDABLE_JOB_STATUSES,
                )

                job.status = (
                    PrintJobStatus.DISCARDED
                )

                job.finished_at = now

            # --------------------------------------------
            # ADELANTAR REINTENTO
            # --------------------------------------------

            case PrintJobActionType.RETRY_NOW:

                self._ensure_status(
                    job,
                    (
                        PrintJobStatus.RETRY_WAIT,
                    ),
                )

                self._ensure_printable(
                    printer,
                    job,
                )

                self._ensure_remaining_attempts(
                    job
                )

                job.next_attempt_at = min(
                    job.next_attempt_at,
                    now,
                )

            # --------------------------------------------
            # DESBLOQUEAR
            # --------------------------------------------

            case PrintJobActionType.UNBLOCK:

                self._ensure_status(
                    job,
                    (
                        PrintJobStatus.BLOCKED,
                    ),
                )

                self._ensure_printable(
                    printer,
                    job,
                )

                if request.additional_attempts is not None:

                    self._authorize_retry_cycle(
                        job,
                        request.additional_attempts,
                    )

                else:

                    self._ensure_remaining_attempts(
                        job
                    )

                self._make_pending(
                    job,
                    now,
                )

            # --------------------------------------------
            # REINTENTAR TRABAJO FALLIDO
            # --------------------------------------------

            case PrintJobActionType.RETRY_FAILED:

                self._ensure_status(
                    job,
                    (
                        PrintJobStatus.FAILED,
                    ),
                )

                self._ensure_printable(
                    printer,
                    job,
                )

                self._authorize_retry_cycle(
                    job,
                    request.additional_attempts,
                )

                self._make_pending(
                    job,
                    now,
                )

            # --------------------------------------------
            # CONFIRMAR ENTREGA MANUALMENTE
            # --------------------------------------------

            case PrintJobActionType.CONFIRM_DELIVERY:

                self._ensure_status(
                    job,
                    (
                        PrintJobStatus.UNCERTAIN,
                    ),
                )

                job.status = (
                    PrintJobStatus.CONFIRMED
                )

                job.finished_at = now

            # --------------------------------------------
            # AUTORIZAR REENVÍO INCIERTO
            # --------------------------------------------

            case PrintJobActionType.RETRY_UNCERTAIN:

                self._ensure_status(
                    job,
                    (
                        PrintJobStatus.UNCERTAIN,
                    ),
                )

                if not request.duplicate_risk_acknowledged:

                    raise DomainError(
                        "Possible duplicate delivery "
                        "must be acknowledged",

                        code=(
                            ErrorCode
                            .PRINT_JOB_DUPLICATE_RISK_NOT_ACKNOWLEDGED
                        ),

                        context={
                            "job_id": job.id,
                        },
                    )

                self._ensure_printable(
                    printer,
                    job,
                )

                self._authorize_retry_cycle(
                    job,
                    request.additional_attempts,
                )

                self._make_pending(
                    job,
                    now,
                )

                job.authorized_resend = True

            # --------------------------------------------
            # ACCIÓN TODAVÍA NO IMPLEMENTADA
            # --------------------------------------------

            case _:

                raise DomainError(
                    "Unsupported administrative action",

                    code=ErrorCode.INVALID_OPERATION,
                )

    # -------------------------------------------------------
    # Registrar acción administrativa
    # -------------------------------------------------------

    def _insert_action(
        self,
        job: PrintJob,
        actor_id: int,
        action_type: PrintJobActionType,
        request: PrintJobActionRequest,
        request_data: dict,
        previous: dict,
        resulting: dict,
    ) -> PrintJobAction:

        action = PrintJobAction(

            restaurant_id=job.restaurant_id,

            print_job_id=job.id,

            actor_id=actor_id,

            operation_id=request.operation_id,

            action_type=action_type,

            previous_status=PrintJobStatus(
                previous["status"]
            ),

            resulting_status=PrintJobStatus(
                resulting["status"]
            ),

            reason=request.reason,

            previous_attempts=(
                previous["attempts"]
            ),

            resulting_attempts=(
                resulting["attempts"]
            ),

            previous_max_attempts=(
                previous["max_attempts"]
            ),

            resulting_max_attempts=(
                resulting["max_attempts"]
            ),

            related_job_id=None,

            details={

                "schema_version": 1,

                "request": request_data,

                "previous": previous,

                "resulting": resulting,

            },
        )

        self.db.add(action)

        self.db.flush()

        return action

    # -------------------------------------------------------
    # Ejecutar operación administrativa
    # -------------------------------------------------------

    def _execute_action(
        self,
        restaurant_id: int,
        job_id: int,
        actor_id: int,
        action_type: PrintJobActionType,
        request: PrintJobActionRequest,
    ) -> PrintJobAction:

        # Validar nuevamente la solicitud utilizando
        # el schema correspondiente a la acción.

        request_schema = {

            PrintJobActionType.DISCARD:
                PrintJobActionRequest,

            PrintJobActionType.RETRY_NOW:
                PrintJobActionRequest,

            PrintJobActionType.UNBLOCK:
                PrintJobUnblockRequest,

            PrintJobActionType.RETRY_FAILED:
                PrintJobRetryRequest,

            PrintJobActionType.CONFIRM_DELIVERY:
                PrintJobActionRequest,

            PrintJobActionType.RETRY_UNCERTAIN:
                PrintJobRetryUncertainRequest,

        }.get(action_type)

        if request_schema is None:

            raise DomainError(
                "Unsupported administrative action",
                code=ErrorCode.INVALID_OPERATION,
            )

        request = request_schema.model_validate(
            request.model_dump()
        )

        # -----------------------------------------------
        # 1. Autorización
        # -----------------------------------------------

        self._ensure_admin(
            restaurant_id,
            actor_id,
        )

        # -----------------------------------------------
        # 2. Serializar solicitudes con igual UUID
        # -----------------------------------------------

        self._lock_operation(
            restaurant_id,
            request.operation_id,
        )

        request_data = self._request_data(
            request
        )

        # -----------------------------------------------
        # 3. Resolver repetición idempotente
        # -----------------------------------------------

        existing = self._find_action(
            restaurant_id,
            request.operation_id,
        )

        if existing is not None:

            return self._validate_existing_action(
                action=existing,

                job_id=job_id,

                actor_id=actor_id,

                action_type=action_type,

                request_data=request_data,
            )

        # -----------------------------------------------
        # 4. Bloquear Printer y PrintJob
        # -----------------------------------------------

        printer, job = self._lock_job(
            restaurant_id,
            job_id,
        )

        # -----------------------------------------------
        # 5. Comprobar estado esperado
        # -----------------------------------------------

        self._ensure_expected_state(
            job,
            request,
        )

        # -----------------------------------------------
        # 6. Capturar estado anterior
        # -----------------------------------------------

        previous = self._snapshot(job)

        now = self._now()

        # -----------------------------------------------
        # 7. Aplicar modificación
        # -----------------------------------------------

        self._apply_action(
            printer=printer,

            job=job,

            action_type=action_type,

            request=request,

            now=now,
        )

        # -----------------------------------------------
        # 8. Capturar estado resultante
        # -----------------------------------------------

        resulting = self._snapshot(job)

        # -----------------------------------------------
        # 9. Persistir modificación y auditoría
        # -----------------------------------------------

        return self._insert_action(
            job=job,

            actor_id=actor_id,

            action_type=action_type,

            request=request,

            request_data=request_data,

            previous=previous,

            resulting=resulting,
        )

    # -------------------------------------------------------
    # Descartar trabajo
    # -------------------------------------------------------

    def discard_job(
        self,
        restaurant_id: int,
        job_id: int,
        actor_id: int,
        request: PrintJobActionRequest,
    ) -> PrintJobAction:

        return self._execute_action(
            restaurant_id,
            job_id,
            actor_id,
            PrintJobActionType.DISCARD,
            request,
        )

    # -------------------------------------------------------
    # Adelantar reintento
    # -------------------------------------------------------

    def retry_now(
        self,
        restaurant_id: int,
        job_id: int,
        actor_id: int,
        request: PrintJobActionRequest,
    ) -> PrintJobAction:

        return self._execute_action(
            restaurant_id,
            job_id,
            actor_id,
            PrintJobActionType.RETRY_NOW,
            request,
        )

    # -------------------------------------------------------
    # Desbloquear trabajo
    # -------------------------------------------------------

    def unblock_job(
        self,
        restaurant_id: int,
        job_id: int,
        actor_id: int,
        request: PrintJobUnblockRequest,
    ) -> PrintJobAction:

        return self._execute_action(
            restaurant_id,
            job_id,
            actor_id,
            PrintJobActionType.UNBLOCK,
            request,
        )

    # -------------------------------------------------------
    # Autorizar nuevos intentos
    # -------------------------------------------------------

    def retry_failed_job(
        self,
        restaurant_id: int,
        job_id: int,
        actor_id: int,
        request: PrintJobRetryRequest,
    ) -> PrintJobAction:

        return self._execute_action(
            restaurant_id,
            job_id,
            actor_id,
            PrintJobActionType.RETRY_FAILED,
            request,
        )

    # -------------------------------------------------------
    # Confirmar entrega incierta
    # -------------------------------------------------------

    def confirm_delivery(
        self,
        restaurant_id: int,
        job_id: int,
        actor_id: int,
        request: PrintJobActionRequest,
    ) -> PrintJobAction:

        return self._execute_action(
            restaurant_id,
            job_id,
            actor_id,
            PrintJobActionType.CONFIRM_DELIVERY,
            request,
        )

    # -------------------------------------------------------
    # Autorizar reenvío de entrega incierta
    # -------------------------------------------------------

    def retry_uncertain_job(
        self,
        restaurant_id: int,
        job_id: int,
        actor_id: int,
        request: PrintJobRetryUncertainRequest,
    ) -> PrintJobAction:

        return self._execute_action(
            restaurant_id,
            job_id,
            actor_id,
            PrintJobActionType.RETRY_UNCERTAIN,
            request,
        )

    # -------------------------------------------------------
    # Consultar historial administrativo
    # -------------------------------------------------------

    def list_actions(
        self,
        restaurant_id: int,
        job_id: int,
        actor_id: int,
        limit: int = 100,
        offset: int = 0,
    ) -> list[PrintJobAction]:

        if not 1 <= limit <= 500:

            raise ValueError("Invalid limit")

        if offset < 0:

            raise ValueError("Invalid offset")

        self._ensure_admin(
            restaurant_id,
            actor_id,
        )

        job_exists = self.db.execute(
            select(PrintJob.id)
            .where(
                PrintJob.restaurant_id
                == restaurant_id,

                PrintJob.id == job_id,
            )
        ).scalar_one_or_none()

        if job_exists is None:

            raise DomainError(
                "Print job not found",

                code=ErrorCode.PRINT_JOB_NOT_FOUND,
            )

        stmt = (
            select(PrintJobAction)
            .where(
                PrintJobAction.restaurant_id
                == restaurant_id,

                PrintJobAction.print_job_id
                == job_id,
            )
            .order_by(
                PrintJobAction.id.desc()
            )
            .limit(limit)
            .offset(offset)
        )

        return list(
            self.db.execute(stmt)
            .scalars()
            .all()
        )

    # -------------------------------------------------------
    # Consultar estado administrativo observado
    # -------------------------------------------------------

    def get_action_state(
        self,
        restaurant_id: int,
        job_id: int,
        actor_id: int,
    ) -> dict:

        self._ensure_admin(
            restaurant_id,
            actor_id,
        )

        last_action_id = (
            select(func.max(PrintJobAction.id))
            .where(
                PrintJobAction.restaurant_id
                == PrintJob.restaurant_id,

                PrintJobAction.print_job_id
                == PrintJob.id,
            )
            .correlate(PrintJob)
            .scalar_subquery()
        )

        stmt = (
            select(
                PrintJob.status,
                PrintJob.attempts,
                PrintJob.started_at,
                last_action_id,
            )
            .where(
                PrintJob.restaurant_id
                == restaurant_id,

                PrintJob.id == job_id,
            )
        )

        row = self.db.execute(
            stmt
        ).one_or_none()

        if row is None:

            raise DomainError(
                "Print job not found",

                code=ErrorCode.PRINT_JOB_NOT_FOUND,
            )

        return {

            "expected_status": row[0],

            "expected_attempts": row[1],

            "expected_started_at": row[2],

            "expected_last_action_id": row[3],

        }