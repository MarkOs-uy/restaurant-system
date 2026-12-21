import logging

from contextlib import contextmanager
from collections.abc import Iterator

from sqlalchemy import select, func
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from pydantic import ValidationError

from app.domain.events.websocket import WSEvent
from app.services.event_service import EventService
from app.models.user import UserRole

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode
from app.domain.printing.print_job_policy import (
    RESOLVED_JOB_STATUSES as PRINT_RESOLVED_STATUSES,
)

from app.models.printer import Printer
from app.models.print_job import PrintJob
from app.models.enums import PrintJobStatus

from app.schemas.printer import (
    PrinterBase,
    PrinterCreate,
    PrinterUpdate,
    PrinterTestResponse,
)

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.network_policy import (
    PrinterNetworkPolicy,
)

from app.infrastructure.printing.test_ticket_formatter import (
    TestTicketFormatter,
)

from app.infrastructure.printing.print_retry import (
    print_with_retry,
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

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)


logger = logging.getLogger(__name__)

class PrinterService:

    """
    Servicio encargado de la lógica de negocio relacionada
    con las impresoras.

    Responsabilidades:
    - Gestionar la creación y actualización de impresoras.
    - Consultar impresoras por restaurante.
    - Validar las reglas de negocio.
    - Garantizar el aislamiento multi-tenant.
    - Gestionar la activación y desactivación.
    - Lanzar DomainError ante operaciones inválidas.
    """

    TECHNICAL_FIELDS = frozenset({

        "driver_type",
        "connection_type",

        "host",
        "port",

        "paper_width_mm",
        "chars_per_line",

        "encoding",
        "escpos_code_page",
        "disable_multibyte_mode",

        "supports_cut",

    })

    RESOLVED_JOB_STATUSES = PRINT_RESOLVED_STATUSES

    def __init__(self, db: Session) -> None:
        self.db = db

    # -------------------------------------------------------
    # Comprobar si el nombre de la impresora ya existe
    # -------------------------------------------------------

    def _printer_name_exists(
        self,
        restaurant_id: int,
        name: str,
        exclude_id: int | None = None
    ) -> bool:

        query = (
            self.db.query(Printer)
            .filter(
                Printer.restaurant_id == restaurant_id,
                Printer.name == name
            )
        )

        if exclude_id is not None:
            query = query.filter(
                Printer.id != exclude_id
            )

        return query.first() is not None

    # -------------------------------------------------------
    # Obtener impresora - método privado
    # -------------------------------------------------------

    def _get_printer(
        self,
        restaurant_id: int,
        printer_id: int,
        for_update: bool = False
    ) -> Printer:

        query = (
            self.db.query(Printer)
            .filter(
                Printer.id == printer_id,
                Printer.restaurant_id == restaurant_id
            )
        )

        if for_update:

            query = (
                query
                .populate_existing()
                .with_for_update()
            )

        printer = query.first()

        if printer is None:
            raise DomainError(
                "Printer not found",
                code=ErrorCode.PRINTER_NOT_FOUND,
                context={"printer_id": printer_id}
            )

        return printer

    # -------------------------------------------------------
    # Guardar cambios
    # -------------------------------------------------------

    def _commit(
        self,
        printer: Printer
    ) -> Printer:

        name = printer.name

        try:
            self.db.flush()
            EventService(self.db).emit(
                restaurant_id=printer.restaurant_id,
                event_type=WSEvent.PRINTER_UPDATED,
                payload={"printer_id": printer.id},
                target="role",
                target_id=UserRole.ADMIN.value,
            )
            self.db.commit()

        except IntegrityError as exc:

            self.db.rollback()

            constraint_name = getattr(
                getattr(exc.orig, "diag", None),
                "constraint_name",
                None
            )

            if constraint_name == "uq_printer_name_per_restaurant":

                raise DomainError(
                    "Printer name already exists",
                    code=ErrorCode.PRINTER_NAME_ALREADY_EXISTS,
                    context={"name": name}
                ) from exc

            raise

        except Exception:

            self.db.rollback()
            raise

        self.db.refresh(printer)

        return printer

    # -------------------------------------------------------
    # Impedir cambios técnicos con trabajos no resueltos
    # -------------------------------------------------------

    def _ensure_no_unresolved_jobs(
        self,
        printer: Printer,
    ) -> None:

        stmt = (
            select(func.count(PrintJob.id))
            .where(
                PrintJob.restaurant_id
                == printer.restaurant_id,

                PrintJob.printer_id
                == printer.id,

                PrintJob.status.not_in(
                    self.RESOLVED_JOB_STATUSES
                ),
            )
        )

        unresolved_count = (
            self.db.execute(stmt)
            .scalar_one()
        )

        if unresolved_count > 0:

            raise DomainError(
                "Printer has unresolved print jobs",

                code=(
                    ErrorCode
                    .PRINTER_HAS_UNRESOLVED_JOBS
                ),

                context={
                    "printer_id": printer.id,
                    "unresolved_jobs": unresolved_count,
                },
            )


    # -------------------------------------------------------
    # Impedir cambios operativos durante procesamiento
    # -------------------------------------------------------

    def _ensure_no_processing_jobs(
        self,
        printer: Printer,
    ) -> None:

        stmt = (
            select(PrintJob.id)
            .where(
                PrintJob.restaurant_id
                == printer.restaurant_id,

                PrintJob.printer_id
                == printer.id,

                PrintJob.status
                == PrintJobStatus.PROCESSING,
            )
            .limit(1)
        )

        processing_job_id = (
            self.db.execute(stmt)
            .scalar_one_or_none()
        )

        if processing_job_id is not None:

            raise DomainError(
                "Printer has a processing print job",

                code=(
                    ErrorCode
                    .PRINTER_HAS_PROCESSING_JOBS
                ),

                context={
                    "printer_id": printer.id,
                    "job_id": processing_job_id,
                },
            )

    # -------------------------------------------------------
    # Proteger configuración de la impresora
    # -------------------------------------------------------

    @contextmanager
    def _configuration_guard(
        self,
        printer_id: int,
    ) -> Iterator[PrinterLock]:

        try:

            printer_lock = PrinterLock.from_env()

            with printer_lock.acquire_configuration(
                printer_id
            ):

                yield printer_lock

        except PrinterBusyError as exc:

            raise DomainError(
                "Printer configuration is currently busy",

                code=ErrorCode.PRINTER_BUSY,

                context={
                    "printer_id": printer_id,
                },
            ) from exc

        except PrinterLockError as exc:

            logger.error(
                "Printer configuration lock failed "
                "printer=%s",
                printer_id,
                exc_info=True,
            )

            raise DomainError(
                "Could not guarantee exclusive "
                "printer configuration access",

                code=ErrorCode.PRINTER_LOCK_FAILED,

                context={
                    "printer_id": printer_id,
                },
            ) from exc

    # -------------------------------------------------------
    # Obtener impresora
    # -------------------------------------------------------

    def get_printer(
        self,
        restaurant_id: int,
        printer_id: int
    ) -> Printer:

        return self._get_printer(
            restaurant_id,
            printer_id
        )

    # -------------------------------------------------------
    # Crear impresora
    # -------------------------------------------------------

    def create_printer(
        self,
        restaurant_id: int,
        data: PrinterCreate
    ) -> Printer:

        if self._printer_name_exists(
            restaurant_id,
            data.name
        ):

            raise DomainError(
                "Printer name already exists",
                code=ErrorCode.PRINTER_NAME_ALREADY_EXISTS,
                context={"name": data.name}
            )

        printer = Printer(
            restaurant_id=restaurant_id,
            **data.model_dump()
        )

        self.db.add(printer)

        return self._commit(printer)

    # -------------------------------------------------------
    # Listar impresoras
    # -------------------------------------------------------

    def list_printers(
        self,
        restaurant_id: int,
        active: bool | None = True
    ) -> list[Printer]:

        query = (
            self.db.query(Printer)
            .filter(
                Printer.restaurant_id == restaurant_id
            )
        )

        if active is not None:

            query = query.filter(
                Printer.active == active
            )

        return (
            query
            .order_by(Printer.name)
            .all()
        )

    # -------------------------------------------------------
    # Actualizar impresora
    # -------------------------------------------------------

    # -------------------------------------------------------
    # Actualizar impresora
    # -------------------------------------------------------

    def update_printer(
        self,
        restaurant_id: int,
        printer_id: int,
        data: PrinterUpdate,
    ) -> Printer:

        try:

            printer = self._get_printer(
                restaurant_id,
                printer_id,
                for_update=True,
            )

            changes = data.model_dump(
                exclude_unset=True
            )

            if not changes:

                self.db.commit()

                return printer

            # ------------------------------------------------
            # Construir configuración completa
            # ------------------------------------------------

            current_configuration = {
                field: getattr(printer, field)
                for field in PrinterBase.model_fields
            }

            updated_configuration = {
                **current_configuration,
                **changes,
            }

            # ------------------------------------------------
            # Validar configuración resultante
            # ------------------------------------------------

            try:

                validated = PrinterBase.model_validate(
                    updated_configuration
                )

            except ValidationError as exc:

                errors = [
                    {
                        "field": ".".join(
                            str(part)
                            for part in error["loc"]
                        ) or "configuration",

                        "message": error["msg"],
                    }
                    for error in exc.errors()
                ]

                raise DomainError(
                    "Invalid printer configuration",

                    code=(
                        ErrorCode
                        .PRINTER_INVALID_CONFIGURATION
                    ),

                    context={
                        "errors": errors,
                    },
                ) from exc

            # ------------------------------------------------
            # Detectar solamente cambios efectivos
            # ------------------------------------------------

            effective_changes = {
                field: getattr(validated, field)

                for field in changes

                if getattr(validated, field)
                != current_configuration[field]
            }

            if not effective_changes:

                self.db.commit()

                return printer

            # ------------------------------------------------
            # Validar nombre solamente si cambió
            # ------------------------------------------------

            if "name" in effective_changes:

                if self._printer_name_exists(
                    restaurant_id,
                    validated.name,
                    exclude_id=printer_id,
                ):

                    raise DomainError(
                        "Printer name already exists",

                        code=(
                            ErrorCode
                            .PRINTER_NAME_ALREADY_EXISTS
                        ),

                        context={
                            "name": validated.name,
                        },
                    )

            # ------------------------------------------------
            # Clasificar cambios
            # ------------------------------------------------

            technical_change = bool(
                self.TECHNICAL_FIELDS.intersection(
                    effective_changes
                )
            )

            active_change = (
                "active" in effective_changes
            )

            # ------------------------------------------------
            # Modificación puramente descriptiva
            # ------------------------------------------------

            if not technical_change and not active_change:

                for field, value in effective_changes.items():

                    setattr(
                        printer,
                        field,
                        value,
                    )

                return self._commit(printer)

            # ------------------------------------------------
            # Modificación técnica u operativa
            # ------------------------------------------------

            with self._configuration_guard(
                printer_id
            ):

                if technical_change:

                    self._ensure_no_unresolved_jobs(
                        printer
                    )

                if active_change:

                    self._ensure_no_processing_jobs(
                        printer
                    )

                for field, value in effective_changes.items():

                    setattr(
                        printer,
                        field,
                        value,
                    )

                return self._commit(printer)

        except Exception:

            self.db.rollback()

            raise

    # -------------------------------------------------------
    # Activar / desactivar impresora
    # -------------------------------------------------------

    def set_printer_active(
        self,
        restaurant_id: int,
        printer_id: int,
        active: bool,
    ) -> Printer:

        return self.update_printer(
            restaurant_id=restaurant_id,
            printer_id=printer_id,
            data=PrinterUpdate(
                active=active
            ),
        )

    # -------------------------------------------------------
    # Activar impresora
    # -------------------------------------------------------

    def activate_printer(
        self,
        restaurant_id: int,
        printer_id: int
    ) -> Printer:

        return self.set_printer_active(
            restaurant_id,
            printer_id,
            active=True
        )

    # -------------------------------------------------------
    # Desactivar impresora
    # -------------------------------------------------------

    def deactivate_printer(
        self,
        restaurant_id: int,
        printer_id: int
    ) -> Printer:

        return self.set_printer_active(
            restaurant_id,
            printer_id,
            active=False
        )

    # -------------------------------------------------------
    # Realizar prueba de impresión
    # -------------------------------------------------------

    def _test_print_locked(
        self,
        restaurant_id: int,
        printer_id: int,
    ) -> PrinterTestResponse:

        printer = self._get_printer(
            restaurant_id,
            printer_id,
        )

        if not printer.active:

            raise DomainError(
                "Printer is inactive",
                code=ErrorCode.PRINTER_INACTIVE,
                context={
                    "printer_id": printer_id,
                }
            )

        max_attempts = 3

        try:

            # Construir política de seguridad
            policy = PrinterNetworkPolicy.from_env()

            # Construir fábrica
            factory = PrinterFactory(
                network_policy=policy,
            )

            # Construir driver
            driver = factory.create(printer)

            # Generar ticket de diagnóstico
            formatter = TestTicketFormatter(printer)

            text = formatter.format()

            # Finalizar la transacción de lectura.
            # El driver y el texto ya contienen todo
            # lo necesario para imprimir.
            self.db.rollback()

            # Enviar ticket con reintentos de conexión
            attempts = print_with_retry(
                driver=driver,
                text=text,
                cut=True,
                max_attempts=max_attempts,
                initial_delay=1.0,
            )

        except PrinterConfigurationError as exc:

            logger.warning(
                "Invalid printer configuration printer=%s",
                printer_id,
                exc_info=True,
            )

            raise DomainError(
                "Invalid printer configuration",
                code=ErrorCode.PRINTER_INVALID_CONFIGURATION,
                context={
                    "printer_id": printer_id,
                }
            ) from exc

        except PrinterNetworkPolicyError as exc:

            logger.warning(
                "Printer destination not allowed printer=%s",
                printer_id,
                exc_info=True,
            )

            raise DomainError(
                "Printer destination is not allowed",
                code=ErrorCode.PRINTER_HOST_NOT_ALLOWED,
                context={
                    "printer_id": printer_id,
                }
            ) from exc

        except PrinterUnsupportedDriverError as exc:

            raise DomainError(
                "Unsupported printer driver",
                code=ErrorCode.PRINTER_UNSUPPORTED_DRIVER,
                context={
                    "printer_id": printer_id,
                }
            ) from exc

        except PrinterConnectionError as exc:

            logger.warning(
                "Printer connection failed printer=%s attempts=%s",
                printer_id,
                max_attempts,
                exc_info=True,
            )

            raise DomainError(
                "Could not connect to printer",
                code=ErrorCode.PRINTER_CONNECTION_FAILED,
                context={
                    "printer_id": printer_id,
                    "attempts": max_attempts,
                }
            ) from exc

        except PrinterSendError as exc:

            logger.error(
                "Printer data transmission failed printer=%s",
                printer_id,
                exc_info=True,
            )

            raise DomainError(
                "Could not send data to printer",
                code=ErrorCode.PRINTER_PRINT_FAILED,
                context={
                    "printer_id": printer_id,
                    "delivery_uncertain": True,
                }
            ) from exc

        except PrinterBusyError as exc:

            logger.warning(
                "Printer is busy printer=%s",
                printer_id,
            )

            raise DomainError(
                "Printer is currently busy",
                code=ErrorCode.PRINTER_BUSY,
                context={
                    "printer_id": printer_id,
                },
            ) from exc

        except PrinterLockError as exc:

            logger.error(
                "Printer lock failed printer=%s",
                printer_id,
                exc_info=True,
            )

            raise DomainError(
                "Could not guarantee exclusive printer access",
                code=ErrorCode.PRINTER_LOCK_FAILED,
                context={
                    "printer_id": printer_id,
                },
            ) from exc

        logger.info(
            "Printer test sent restaurant=%s printer=%s attempts=%s",
            restaurant_id,
            printer_id,
            attempts,
        )

        return PrinterTestResponse(
            printer_id=printer_id,
            status="sent",
            message="Datos enviados correctamente a la impresora",
            attempts=attempts,
            physical_print_confirmed=False,
        )

    # -------------------------------------------------------
    # Realizar diagnóstico con configuración protegida
    # -------------------------------------------------------

    def test_print(
        self,
        restaurant_id: int,
        printer_id: int,
    ) -> PrinterTestResponse:

        try:

            # Validar existencia y pertenencia
            # antes de adquirir el bloqueo.

            self._get_printer(
                restaurant_id,
                printer_id,
            )

            # Finalizar la transacción de validación.
            # También expira los objetos ORM existentes.

            self.db.rollback()

            # Proteger configuración desde antes de
            # consultar nuevamente la impresora.

            with self._configuration_guard(
                printer_id
            ):

                return self._test_print_locked(
                    restaurant_id=restaurant_id,
                    printer_id=printer_id,
                )

        finally:

            # Garantizar que no quede una transacción
            # de lectura abierta ante un fallo temprano.

            self.db.rollback()