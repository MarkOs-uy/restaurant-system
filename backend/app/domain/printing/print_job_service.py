from typing import Any
from uuid import UUID

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from sqlalchemy.dialects.postgresql import insert

from pydantic import ValidationError

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode

from app.domain.printing.print_job_policy import (
    ADMIN_ATTENTION_JOB_STATUSES,
)

from app.models.enums import PrintJobStatus

from app.models.print_job import PrintJob
from app.models.printer import Printer
from app.models.production_station import ProductionStation
from app.models.order import Order
from app.models.user import User

from app.schemas.kitchen_ticket import KitchenTicketData


class PrintJobService:

    """
    Servicio encargado de gestionar trabajos de impresión.

    Responsabilidades:

    - Validar las instantáneas de comandas.
    - Garantizar el aislamiento entre restaurantes.
    - Crear trabajos de impresión persistentes.
    - Prevenir duplicaciones por operación y estación.
    - Determinar el estado inicial de los trabajos.
    - Consultar trabajos existentes.

    Este servicio no realiza operaciones de impresión,
    conexiones TCP ni commits propios.
    """

    DEFAULT_MAX_ATTEMPTS = 6

    def __init__(self, db: Session) -> None:

        self.db = db

    # -------------------------------------------------------
    # Obtener trabajo de impresión
    # -------------------------------------------------------

    def _get_job(
        self,
        restaurant_id: int,
        job_id: int,
    ) -> PrintJob:

        job = (
            self.db.query(PrintJob)
            .filter(
                PrintJob.id == job_id,
                PrintJob.restaurant_id == restaurant_id,
            )
            .first()
        )

        if job is None:

            raise DomainError(
                "Print job not found",
                code=ErrorCode.PRINT_JOB_NOT_FOUND,
                context={
                    "job_id": job_id,
                },
            )

        return job

    # -------------------------------------------------------
    # Buscar trabajo por operación y estación
    # -------------------------------------------------------

    def _find_by_operation(
        self,
        restaurant_id: int,
        operation_id: UUID,
        station_id: int,
    ) -> PrintJob | None:

        stmt = (
            select(PrintJob)
            .where(
                PrintJob.restaurant_id == restaurant_id,
                PrintJob.operation_id == operation_id,
                PrintJob.station_id == station_id,
            )
        )

        return (
            self.db.execute(stmt)
            .scalar_one_or_none()
        )

    # -------------------------------------------------------
    # Validar y reconstruir instantánea
    # -------------------------------------------------------

    @staticmethod
    def _validate_ticket(
        restaurant_id: int,
        ticket: KitchenTicketData,
    ) -> KitchenTicketData:

        try:

            validated_ticket = (
                KitchenTicketData.model_validate(
                    ticket.model_dump(mode="python")
                )
            )

        except ValidationError as exc:

            raise DomainError(
                "Invalid print job payload",
                code=ErrorCode.PRINT_JOB_INVALID_PAYLOAD,
            ) from exc

        if validated_ticket.restaurant_id != restaurant_id:

            raise DomainError(
                "Invalid print job restaurant",
                code=ErrorCode.PRINT_JOB_INVALID_PAYLOAD,
                context={
                    "field": "restaurant_id",
                },
            )

        # Evitar repetir un mismo ítem dentro
        # de una misma instantánea.

        item_ids = [
            item.order_item_id
            for item in validated_ticket.items
        ]

        if len(item_ids) != len(set(item_ids)):

            raise DomainError(
                "Duplicated order items in print payload",
                code=ErrorCode.PRINT_JOB_INVALID_PAYLOAD,
                context={
                    "field": "items",
                },
            )

        return validated_ticket

    # -------------------------------------------------------
    # Validar existencia de la orden
    # -------------------------------------------------------

    def _validate_order(
        self,
        restaurant_id: int,
        order_id: int,
    ) -> None:

        stmt = (
            select(Order.id)
            .where(
                Order.id == order_id,
                Order.restaurant_id == restaurant_id,
            )
        )

        order_exists = (
            self.db.execute(stmt)
            .scalar_one_or_none()
        )

        if order_exists is None:

            raise DomainError(
                "Order not found",
                code=ErrorCode.ORDER_NOT_FOUND,
                context={
                    "order_id": order_id,
                },
            )

    # -------------------------------------------------------
    # Validar existencia del usuario
    # -------------------------------------------------------

    def _validate_user(
        self,
        restaurant_id: int,
        user_id: int,
    ) -> None:

        stmt = (
            select(User.id)
            .where(
                User.id == user_id,
                User.restaurant_id == restaurant_id,
            )
        )

        user_exists = (
            self.db.execute(stmt)
            .scalar_one_or_none()
        )

        if user_exists is None:

            raise DomainError(
                "User not found",
                code=ErrorCode.USER_NOT_FOUND,
                context={
                    "user_id": user_id,
                },
            )

    # -------------------------------------------------------
    # Obtener estación
    # -------------------------------------------------------

    def _get_station(
        self,
        restaurant_id: int,
        station_id: int,
    ) -> ProductionStation:

        stmt = (
            select(ProductionStation)
            .where(
                ProductionStation.id == station_id,
                ProductionStation.restaurant_id
                == restaurant_id,
            )
            .execution_options(
                populate_existing=True
            )
            .with_for_update()
        )

        station = (
            self.db.execute(stmt)
            .scalar_one_or_none()
        )

        if station is None:

            raise DomainError(
                "Station not found",
                code=ErrorCode.STATION_NOT_FOUND,
                context={
                    "station_id": station_id,
                },
            )

        return station

    # -------------------------------------------------------
    # Obtener impresora
    # -------------------------------------------------------

    def _get_printer(
        self,
        restaurant_id: int,
        printer_id: int,
    ) -> Printer:

        stmt = (
            select(Printer)
            .where(
                Printer.id == printer_id,
                Printer.restaurant_id == restaurant_id,
            )
            .execution_options(
                populate_existing=True
            )
            .with_for_update()
        )

        printer = (
            self.db.execute(stmt)
            .scalar_one_or_none()
        )

        if printer is None:

            raise DomainError(
                "Printer not found",
                code=ErrorCode.PRINTER_NOT_FOUND,
                context={
                    "printer_id": printer_id,
                },
            )

        return printer

    # -------------------------------------------------------
    # Comprobar idempotencia
    # -------------------------------------------------------

    @staticmethod
    def _validate_existing_job(
        existing_job: PrintJob,
        ticket: KitchenTicketData,
        payload: dict[str, Any],
    ) -> PrintJob:

        same_content = (
            existing_job.order_id == ticket.order_id
            and existing_job.station_id == ticket.station_id
            and existing_job.ticket_type == ticket.ticket_type
            and existing_job.requested_by_id == ticket.sent_by_id
            and existing_job.payload == payload
            and existing_job.reprint_of_id is None
        )

        if not same_content:

            raise DomainError(
                "Print job idempotency conflict",
                code=ErrorCode.PRINT_JOB_IDEMPOTENCY_CONFLICT,
                context={
                    "job_id": existing_job.id,
                    "operation_id": str(
                        existing_job.operation_id
                    ),
                    "station_id": ticket.station_id,
                },
            )

        return existing_job

    # -------------------------------------------------------
    # Crear trabajo de impresión
    # -------------------------------------------------------

    def enqueue(
        self,
        restaurant_id: int,
        operation_id: UUID,
        ticket: KitchenTicketData,
    ) -> PrintJob | None:

        """
        Registra una comanda pendiente de impresión.

        Devuelve:

        - PrintJob si se crea o recupera un trabajo.
        - None si la estación no tiene habilitada
          la impresión automática.

        El commit pertenece al servicio que ejecuta
        la operación de negocio.
        """

        # ---------------------------------------------------
        # Validar instantánea
        # ---------------------------------------------------

        ticket = self._validate_ticket(
            restaurant_id=restaurant_id,
            ticket=ticket,
        )

        payload = ticket.model_dump(mode="json")

        # ---------------------------------------------------
        # Comprobar si la operación ya fue registrada
        # ---------------------------------------------------

        existing_job = self._find_by_operation(
            restaurant_id=restaurant_id,
            operation_id=operation_id,
            station_id=ticket.station_id,
        )

        if existing_job is not None:

            return self._validate_existing_job(
                existing_job,
                ticket,
                payload,
            )

        # ---------------------------------------------------
        # Recuperar y bloquear estación
        # ---------------------------------------------------

        station = self._get_station(
            restaurant_id=restaurant_id,
            station_id=ticket.station_id,
        )

        # Otra transacción podría haber creado el trabajo
        # mientras esperábamos el bloqueo de la estación.

        existing_job = self._find_by_operation(
            restaurant_id=restaurant_id,
            operation_id=operation_id,
            station_id=ticket.station_id,
        )

        if existing_job is not None:

            return self._validate_existing_job(
                existing_job,
                ticket,
                payload,
            )

        # ---------------------------------------------------
        # Validar recursos relacionados
        # ---------------------------------------------------

        self._validate_order(
            restaurant_id=restaurant_id,
            order_id=ticket.order_id,
        )

        self._validate_user(
            restaurant_id=restaurant_id,
            user_id=ticket.sent_by_id,
        )

        # ---------------------------------------------------
        # Estación sin impresión automática
        # ---------------------------------------------------

        if not station.printer_enabled:

            return None

        if station.printer_id is None:

            raise DomainError(
                "An enabled printer is required",
                code=ErrorCode.STATION_PRINTER_REQUIRED,
                context={
                    "station_id": station.id,
                },
            )

        # ---------------------------------------------------
        # Recuperar impresora asignada
        # ---------------------------------------------------

        printer = self._get_printer(
            restaurant_id=restaurant_id,
            printer_id=station.printer_id,
        )

        # ---------------------------------------------------
        # Determinar estado inicial
        # ---------------------------------------------------

        initial_status = PrintJobStatus.PENDING

        last_error_code = None

        last_error = None

        if not printer.active:

            initial_status = PrintJobStatus.BLOCKED

            last_error_code = (
                ErrorCode.PRINTER_INACTIVE.value
            )

            last_error = (
                "Printer is inactive"
            )

        # ---------------------------------------------------
        # Insertar trabajo de manera idempotente
        # ---------------------------------------------------

        stmt = (
            insert(PrintJob)
            .values(
                restaurant_id=restaurant_id,
                printer_id=printer.id,
                station_id=station.id,
                order_id=ticket.order_id,
                operation_id=operation_id,
                requested_by_id=ticket.sent_by_id,
                ticket_type=ticket.ticket_type,
                payload=payload,
                status=initial_status,
                attempts=0,
                max_attempts=self.DEFAULT_MAX_ATTEMPTS,
                last_error_code=last_error_code,
                last_error=last_error,
            )
            .on_conflict_do_nothing(
                constraint="uq_print_job_operation_station"
            )
            .returning(PrintJob.id)
        )

        job_id = (
            self.db.execute(stmt)
            .scalar_one_or_none()
        )

        # ---------------------------------------------------
        # Inserción exitosa
        # ---------------------------------------------------

        if job_id is not None:

            return self._get_job(
                restaurant_id=restaurant_id,
                job_id=job_id,
            )

        # ---------------------------------------------------
        # Otra transacción ya creó el trabajo
        # ---------------------------------------------------

        existing_job = self._find_by_operation(
            restaurant_id=restaurant_id,
            operation_id=operation_id,
            station_id=ticket.station_id,
        )

        if existing_job is None:

            raise RuntimeError(
                "Conflicting print job could not be retrieved"
            )

        return self._validate_existing_job(
            existing_job,
            ticket,
            payload,
        )

    # -------------------------------------------------------
    # Obtener trabajo de impresión
    # -------------------------------------------------------

    def get_job(
        self,
        restaurant_id: int,
        job_id: int,
    ) -> PrintJob:

        return self._get_job(
            restaurant_id,
            job_id,
        )

    # -------------------------------------------------------
    # Listar trabajos de impresión
    # -------------------------------------------------------

    def list_jobs(
        self,
        restaurant_id: int,
        status: PrintJobStatus | None = None,
        printer_id: int | None = None,
        station_id: int | None = None,
        order_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[PrintJob]:

        if not 1 <= limit <= 500:

            raise ValueError(
                "Limit must be between 1 and 500"
            )

        if offset < 0:

            raise ValueError(
                "Offset cannot be negative"
            )

        stmt = (
            select(PrintJob)
            .where(
                PrintJob.restaurant_id == restaurant_id
            )
        )

        if status is not None:

            stmt = stmt.where(
                PrintJob.status == status
            )

        if printer_id is not None:

            stmt = stmt.where(
                PrintJob.printer_id == printer_id
            )

        if station_id is not None:

            stmt = stmt.where(
                PrintJob.station_id == station_id
            )

        if order_id is not None:

            stmt = stmt.where(
                PrintJob.order_id == order_id
            )

        stmt = (
            stmt
            .order_by(PrintJob.id.desc())
            .limit(limit)
            .offset(offset)
        )

        return list(
            self.db.execute(stmt)
            .scalars()
            .all()
        )

        # -------------------------------------------------------
    # Resumen de trabajos que requieren atención
    # -------------------------------------------------------

    def get_attention_summary(
        self,
        restaurant_id: int,
    ) -> dict[PrintJobStatus, int]:

        stmt = (
            select(
                PrintJob.status,
                func.count(PrintJob.id),
            )
            .where(
                PrintJob.restaurant_id == restaurant_id,

                PrintJob.status.in_(
                    ADMIN_ATTENTION_JOB_STATUSES
                ),
            )
            .group_by(PrintJob.status)
        )

        counts = {
            status: 0
            for status in ADMIN_ATTENTION_JOB_STATUSES
        }

        for job_status, quantity in self.db.execute(stmt):

            counts[job_status] = quantity

        return counts