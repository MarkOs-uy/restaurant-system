from sqlalchemy.orm import Session

from sqlalchemy.exc import (
    IntegrityError,
)

from app.domain.events.websocket import WSEvent
from app.services.event_service import EventService
from app.models.user import UserRole

from app.domain.errors.base import DomainError

from app.domain.errors.error_codes import ErrorCode

from app.models.production_station import ProductionStation

from app.models.printer import Printer

from app.schemas.station import (
    StationCreate,
    StationUpdate,
)


class StationService:

    """
    Servicio encargado de la lógica de negocio
    relacionada con las estaciones.

    Responsabilidades:

    - Gestionar estaciones.
    - Validar las reglas de negocio.
    - Gestionar la configuración de impresión.
    - Garantizar el aislamiento por restaurante.
    - Traducir errores conocidos de persistencia.
    """

    def __init__(self, db: Session) -> None:

        self.db = db

    # -------------------------------------------------------
    # Normalizar y validar nombre
    # -------------------------------------------------------

    @staticmethod
    def _validate_name(
        name: str | None,
    ) -> str:

        if name is None or not name.strip():

            raise DomainError(
                "Station name cannot be empty",
                ErrorCode.INVALID_STATION_NAME,
            )

        return name.strip()

    # -------------------------------------------------------
    # Comprobar si el nombre de la estación ya existe
    # -------------------------------------------------------

    def _station_name_exists(
        self,
        restaurant_id: int,
        name: str,
        exclude_id: int | None = None,
    ) -> bool:

        query = (
            self.db.query(ProductionStation)
            .filter(
                ProductionStation.restaurant_id
                == restaurant_id,

                ProductionStation.name == name,
            )
        )

        if exclude_id is not None:

            query = query.filter(
                ProductionStation.id != exclude_id
            )

        return query.first() is not None

    # -------------------------------------------------------
    # Obtener estación - método privado
    # -------------------------------------------------------

    def _get_station(
        self,
        restaurant_id: int,
        station_id: int,
        for_update: bool = False,
    ) -> ProductionStation:

        query = (
            self.db.query(ProductionStation)
            .filter(
                ProductionStation.id == station_id,

                ProductionStation.restaurant_id
                == restaurant_id,
            )
        )

        if for_update:

            query = (
                query
                .populate_existing()
                .with_for_update()
            )

        station = query.first()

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
    # Obtener impresora del restaurante
    # -------------------------------------------------------

    def _get_printer(
        self,
        restaurant_id: int,
        printer_id: int,
    ) -> Printer:

        printer = (
            self.db.query(Printer)
            .filter(
                Printer.id == printer_id,

                Printer.restaurant_id == restaurant_id,
            )
            .populate_existing()
            .with_for_update()
            .first()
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
    # Validar canales de producción
    # -------------------------------------------------------

    @staticmethod
    def _validate_production_channels(
        screen_enabled: bool,
        printer_enabled: bool,
    ) -> None:

        if not isinstance(screen_enabled, bool):

            raise DomainError(
                "Screen enabled must be a boolean",
                code=ErrorCode.STATION_INVALID_CONFIGURATION,
                context={
                    "field": "screen_enabled",
                },
            )

        if not isinstance(printer_enabled, bool):

            raise DomainError(
                "Printer enabled must be a boolean",
                code=ErrorCode.STATION_INVALID_CONFIGURATION,
                context={
                    "field": "printer_enabled",
                },
            )

        if not screen_enabled and not printer_enabled:

            raise DomainError(
                "At least one production channel is required",
                code=ErrorCode.STATION_INVALID_CONFIGURATION,
                context={
                    "screen_enabled": screen_enabled,
                    "printer_enabled": printer_enabled,
                },
            )

    # -------------------------------------------------------
    # Validar configuración de impresión
    # -------------------------------------------------------

    def _validate_printer_configuration(
        self,
        restaurant_id: int,
        printer_id: int | None,
        printer_enabled: bool,
        require_active: bool = False,
    ) -> None:

        # No se puede habilitar la impresión
        # sin una impresora asignada.

        if printer_enabled and printer_id is None:

            raise DomainError(
                "An enabled printer is required",
                code=ErrorCode.STATION_PRINTER_REQUIRED,
            )

        # Una estación puede funcionar sin impresora.

        if printer_id is None:

            return

        # Verificar existencia y pertenencia al restaurante.

        printer = self._get_printer(
            restaurant_id=restaurant_id,
            printer_id=printer_id,
        )

        # No permitir determinadas operaciones
        # sobre impresoras inactivas.

        if require_active and not printer.active:

            raise DomainError(
                "Printer is inactive",
                code=ErrorCode.PRINTER_INACTIVE,
                context={
                    "printer_id": printer_id,
                },
            )

    # -------------------------------------------------------
    # Confirmar cambios
    # -------------------------------------------------------

    def _commit(
        self,
        station: ProductionStation,
    ) -> ProductionStation:

        try:

            # Persistir el evento en la misma transacción que el recurso.
            # El flush obtiene el ID de las altas y valida las restricciones.
            if station.id is None or self.db.is_modified(
                station, include_collections=False
            ):
                self.db.flush()
                events = EventService(self.db)
                for role in (UserRole.ADMIN, UserRole.KITCHEN):
                    events.emit(
                        restaurant_id=station.restaurant_id,
                        event_type=WSEvent.STATION_UPDATED,
                        payload={"station_id": station.id},
                        target="role",
                        target_id=role.value,
                    )

            self.db.commit()

        except IntegrityError as exc:

            self.db.rollback()

            diagnostic = getattr(
                exc.orig,
                "diag",
                None,
            )

            constraint = getattr(
                diagnostic,
                "constraint_name",
                None,
            )

            if constraint == "uq_station_name_per_restaurant":

                raise DomainError(
                    "Station name already exists",
                    code=ErrorCode.STATION_NAME_ALREADY_EXISTS,
                ) from exc

            if constraint == "fk_station_printer_per_restaurant":

                raise DomainError(
                    "Printer not found",
                    code=ErrorCode.PRINTER_NOT_FOUND,
                ) from exc

            if constraint == "ck_station_enabled_printer":

                raise DomainError(
                    "An enabled printer is required",
                    code=ErrorCode.STATION_PRINTER_REQUIRED,
                ) from exc

            if constraint == "ck_station_production_channel":

                raise DomainError(
                    "At least one production channel is required",
                    code=ErrorCode.STATION_INVALID_CONFIGURATION,
                ) from exc

            raise

        except Exception:

            self.db.rollback()

            raise

        self.db.refresh(station)

        return station

    # -------------------------------------------------------
    # Obtener estación
    # -------------------------------------------------------

    def get_station(
        self,
        restaurant_id: int,
        station_id: int,
    ) -> ProductionStation:

        return self._get_station(
            restaurant_id,
            station_id,
        )

    # -------------------------------------------------------
    # Crear estación
    # -------------------------------------------------------
    def create_station(
        self,
        restaurant_id: int,
        data: StationCreate,
    ) -> ProductionStation:

        name = self._validate_name(data.name)

        if self._station_name_exists(
            restaurant_id,
            name,
        ):

            raise DomainError(
                "Station name already exists",
                code=ErrorCode.STATION_NAME_ALREADY_EXISTS,
                context={
                    "name": name,
                },
            )

        # ---------------------------------------------------
        # Validar modalidad de producción
        # ---------------------------------------------------

        self._validate_production_channels(
            screen_enabled=data.screen_enabled,
            printer_enabled=data.printer_enabled,
        )

        # ---------------------------------------------------
        # Validar configuración de impresión
        # ---------------------------------------------------

        self._validate_printer_configuration(
            restaurant_id=restaurant_id,
            printer_id=data.printer_id,
            printer_enabled=data.printer_enabled,
            require_active=True,
        )

        # ---------------------------------------------------
        # Crear estación
        # ---------------------------------------------------

        station = ProductionStation(
            name=name,
            restaurant_id=restaurant_id,
            active=True,
            screen_enabled=data.screen_enabled,
            printer_id=data.printer_id,
            printer_enabled=data.printer_enabled,
        )

        self.db.add(station)

        return self._commit(station)

    # -------------------------------------------------------
    # Listar estaciones
    # -------------------------------------------------------

    def list_stations(
        self,
        restaurant_id: int,
        active: bool | None = True,
    ) -> list[ProductionStation]:

        query = (
            self.db.query(ProductionStation)
            .filter(
                ProductionStation.restaurant_id
                == restaurant_id
            )
        )

        if active is not None:

            query = query.filter(
                ProductionStation.active == active
            )

        return (
            query
            .order_by(ProductionStation.name)
            .all()
        )

    # -------------------------------------------------------
    # Actualizar estación
    # -------------------------------------------------------
    def update_station(
        self,
        restaurant_id: int,
        station_id: int,
        data: StationUpdate,
    ) -> ProductionStation:

        station = self._get_station(
            restaurant_id,
            station_id,
            for_update=True,
        )

        changes = data.model_dump(
            exclude_unset=True
        )

        # ---------------------------------------------------
        # No hay cambios que aplicar
        # ---------------------------------------------------

        if not changes:

            self.db.commit()

            return station

        # ---------------------------------------------------
        # Obtener configuración final
        # ---------------------------------------------------

        name = changes.get(
            "name",
            station.name,
        )

        screen_enabled = changes.get(
            "screen_enabled",
            station.screen_enabled,
        )

        printer_id = changes.get(
            "printer_id",
            station.printer_id,
        )

        printer_enabled = changes.get(
            "printer_enabled",
            station.printer_enabled,
        )

        # ---------------------------------------------------
        # Validar nombre
        # ---------------------------------------------------

        name = self._validate_name(name)

        if name != station.name:

            if self._station_name_exists(
                restaurant_id,
                name,
                exclude_id=station_id,
            ):

                raise DomainError(
                    "Station name already exists",
                    code=ErrorCode.STATION_NAME_ALREADY_EXISTS,
                    context={
                        "name": name,
                    },
                )

        # ---------------------------------------------------
        # Validar modalidad resultante
        # ---------------------------------------------------

        self._validate_production_channels(
            screen_enabled=screen_enabled,
            printer_enabled=printer_enabled,
        )

        # ---------------------------------------------------
        # Detectar cambios efectivos
        # ---------------------------------------------------

        printer_changed = (
            printer_id != station.printer_id
        )

        screen_changed = (
            screen_enabled != station.screen_enabled
        )

        enabling_requested = (
            changes.get("printer_enabled") is True
        )

        # ---------------------------------------------------
        # Detectar transición al modo exclusivamente impreso
        # ---------------------------------------------------

        switching_to_print_only = (
            screen_changed
            and not screen_enabled
            and printer_enabled
        )

        # ---------------------------------------------------
        # Determinar si se exige una impresora activa
        # ---------------------------------------------------

        require_active = (
            printer_changed
            or enabling_requested
            or switching_to_print_only
        )

        # ---------------------------------------------------
        # Determinar si se modificó la configuración
        # ---------------------------------------------------

        production_configuration_changed = (
            "printer_id" in changes
            or "printer_enabled" in changes
            or screen_changed
        )

        if production_configuration_changed:

            self._validate_printer_configuration(
                restaurant_id=restaurant_id,
                printer_id=printer_id,
                printer_enabled=printer_enabled,
                require_active=require_active,
            )

        # ---------------------------------------------------
        # Aplicar configuración validada
        # ---------------------------------------------------

        station.name = name

        station.screen_enabled = screen_enabled

        station.printer_id = printer_id

        station.printer_enabled = printer_enabled

        return self._commit(station)


    # -------------------------------------------------------
    # Establecer estado de una estación
    # -------------------------------------------------------

    def set_station_active(
        self,
        restaurant_id: int,
        station_id: int,
        active: bool,
    ) -> ProductionStation:

        station = self._get_station(
            restaurant_id,
            station_id,
            for_update=True,
        )

        station.active = active

        return self._commit(station)

    # -------------------------------------------------------
    # Activar/desactivar estación
    #
    # Conservado por compatibilidad con el frontend actual.
    # -------------------------------------------------------

    def toggle_station(
        self,
        restaurant_id: int,
        station_id: int,
    ) -> ProductionStation:

        station = self._get_station(
            restaurant_id,
            station_id,
            for_update=True,
        )

        station.active = not station.active

        return self._commit(station)
