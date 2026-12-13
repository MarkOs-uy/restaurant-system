import uuid

from datetime import datetime, timezone

from dataclasses import dataclass

from collections.abc import Callable

from sqlalchemy.exc import IntegrityError

from sqlalchemy.orm import Session

import app.models

from app.db.session import SessionLocal

from app.models.restaurant import Restaurant

from app.models.user import User, UserRole

from app.models.table import Table

from app.models.order import Order, OrderStatus

from app.models.production_station import ProductionStation

from app.models.printer import Printer

from app.models.print_job import PrintJob

from app.models.enums import (
    PrinterDriverType,
    PrinterConnectionType,
    KitchenTicketType,
    PrintJobStatus,
)

from app.schemas.kitchen_ticket import (
    KitchenTicketData,
    KitchenTicketItem,
)

from app.schemas.station import StationUpdate

from app.domain.stations.station_service import (
    StationService,
)

from app.domain.errors.base import DomainError

from app.domain.errors.error_codes import ErrorCode

# -------------------------------------------------------
# Recursos temporales de un restaurante
# -------------------------------------------------------

@dataclass(frozen=True)
class TestRestaurantData:

    restaurant_id: int

    restaurant_name: str

    user_id: int

    username: str

    table_id: int

    table_number: int

    order_id: int

    kitchen_id: int

    bar_id: int

    printer_1_id: int

    printer_2_id: int

# -------------------------------------------------------
# Crear restaurante y recursos de prueba
# -------------------------------------------------------

def create_test_restaurant(
    db: Session,
    label: str,
) -> TestRestaurantData:

    suffix = uuid.uuid4().hex[:10]

    restaurant_name = f"TEST_PRINT_{label}_{suffix}"

    username = f"test_user_{label}_{suffix}"

    # ---------------------------------------------------
    # Restaurante
    # ---------------------------------------------------

    restaurant = Restaurant(
        name=restaurant_name,
        active=True,
        plan="basic",
    )

    db.add(restaurant)

    db.flush()

    # ---------------------------------------------------
    # Usuario
    # ---------------------------------------------------

    user = User(
        restaurant_id=restaurant.id,
        username=username,
        password_hash="NOT_A_REAL_PASSWORD_HASH",
        role=UserRole.ADMIN,
        active=False,
    )

    db.add(user)

    # ---------------------------------------------------
    # Mesa
    # ---------------------------------------------------

    table = Table(
        restaurant_id=restaurant.id,
        number=1,
        active=True,
        capacity=4,
    )

    db.add(table)

    # ---------------------------------------------------
    # Estaciones
    # ---------------------------------------------------

    kitchen = ProductionStation(
        restaurant_id=restaurant.id,
        name="Cocina",
        active=True,
        printer_enabled=False,
    )

    bar = ProductionStation(
        restaurant_id=restaurant.id,
        name="Barra",
        active=True,
        printer_enabled=False,
    )

    db.add_all([
        kitchen,
        bar,
    ])

    # ---------------------------------------------------
    # Impresoras
    # ---------------------------------------------------

    printer_1 = Printer(
        restaurant_id=restaurant.id,
        name=f"Impresora {label}1",
        driver_type=PrinterDriverType.ESCPOS,
        connection_type=PrinterConnectionType.TCP,
        host="192.0.2.10",
        port=9100,
        paper_width_mm=80,
        chars_per_line=48,
        encoding="cp850",
        escpos_code_page=2,
        disable_multibyte_mode=True,
        supports_cut=True,
        active=True,
    )

    printer_2 = Printer(
        restaurant_id=restaurant.id,
        name=f"Impresora {label}2",
        driver_type=PrinterDriverType.ESCPOS,
        connection_type=PrinterConnectionType.TCP,
        host="192.0.2.11",
        port=9100,
        paper_width_mm=80,
        chars_per_line=48,
        encoding="cp850",
        escpos_code_page=2,
        disable_multibyte_mode=True,
        supports_cut=True,
        active=True,
    )

    db.add_all([
        printer_1,
        printer_2,
    ])

    db.flush()

    # ---------------------------------------------------
    # Pedido
    # ---------------------------------------------------

    order = Order(
        restaurant_id=restaurant.id,
        table_id=table.id,
        status=OrderStatus.OPEN,
        discount=0,
    )

    db.add(order)

    db.flush()

    # ---------------------------------------------------
    # Devolver referencias independientes del ORM
    # ---------------------------------------------------

    return TestRestaurantData(
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        user_id=user.id,
        username=user.username,
        table_id=table.id,
        table_number=table.number,
        order_id=order.id,
        kitchen_id=kitchen.id,
        bar_id=bar.id,
        printer_1_id=printer_1.id,
        printer_2_id=printer_2.id,
    )

# -------------------------------------------------------
# Construir un trabajo de impresión
# -------------------------------------------------------

def build_print_job(
    data: TestRestaurantData,
    **overrides,
) -> PrintJob:

    ticket = KitchenTicketData(
        restaurant_id=data.restaurant_id,
        restaurant_name=data.restaurant_name,
        order_id=data.order_id,
        table_number=data.table_number,
        station_id=data.kitchen_id,
        station_name="Cocina",
        ticket_type=KitchenTicketType.NEW_ORDER,
        sent_at=datetime.now(timezone.utc),
        sent_by_id=data.user_id,
        sent_by_username=data.username,
        items=(
            KitchenTicketItem(
                order_item_id=1,
                product_name="Milanesa napolitana",
                quantity=2,
                notes="Sin cebolla",
            ),
        ),
    )

    values = {
        "restaurant_id": data.restaurant_id,

        "printer_id": data.printer_1_id,

        "station_id": data.kitchen_id,

        "order_id": data.order_id,

        "operation_id": uuid.uuid4(),

        "requested_by_id": data.user_id,

        "ticket_type": KitchenTicketType.NEW_ORDER,

        "payload": ticket.model_dump(mode="json"),

        "status": PrintJobStatus.PENDING,

        "attempts": 0,

        "max_attempts": 6,
    }

    values.update(overrides)

    return PrintJob(**values)

# -------------------------------------------------------
# Construir un trabajo reservado por un trabajador
# -------------------------------------------------------

def build_processing_job(
    data: TestRestaurantData,
    **overrides,
) -> PrintJob:

    values = {
        "status": PrintJobStatus.PROCESSING,

        "attempts": 1,

        "worker_id": "TEST_WORKER",

        "claim_token": uuid.uuid4(),

        "started_at": datetime.now(timezone.utc),
    }

    values.update(overrides)

    return build_print_job(
        data,
        **values,
    )

# -------------------------------------------------------
# Ejecutor de pruebas
# -------------------------------------------------------

class TestRunner:

    def __init__(self, db: Session) -> None:

        self.db = db

        self.passed = 0

        self.failed = 0

    # ---------------------------------------------------
    # Ejecutar operación dentro de un SAVEPOINT
    # ---------------------------------------------------

    def _isolated(
        self,
        action: Callable[[], None],
    ) -> None:

        savepoint = self.db.begin_nested()

        try:

            action()

            self.db.flush()

        finally:

            savepoint.rollback()

    # ---------------------------------------------------
    # Registrar prueba exitosa
    # ---------------------------------------------------

    def _pass(self, name: str) -> None:

        self.passed += 1

        print(f"[OK] {name}")

    # ---------------------------------------------------
    # Registrar prueba fallida
    # ---------------------------------------------------

    def _fail(
        self,
        name: str,
        detail: str,
    ) -> None:

        self.failed += 1

        print(f"[ERROR] {name}")

        print(f"        {detail}")

    # ---------------------------------------------------
    # Esperar operación exitosa
    # ---------------------------------------------------

    def expect_success(
        self,
        name: str,
        action: Callable[[], None],
    ) -> None:

        try:

            self._isolated(action)

        except Exception as exc:

            self._fail(
                name,
                f"{type(exc).__name__}: {exc}",
            )

        else:

            self._pass(name)

    # ---------------------------------------------------
    # Esperar una violación de integridad
    # ---------------------------------------------------

    def expect_integrity_error(
        self,
        name: str,
        expected_constraint: str,
        action: Callable[[], None],
    ) -> None:

        try:

            self._isolated(action)

        except IntegrityError as exc:

            diagnostic = getattr(
                exc.orig,
                "diag",
                None,
            )

            actual_constraint = getattr(
                diagnostic,
                "constraint_name",
                None,
            )

            if actual_constraint == expected_constraint:

                self._pass(name)

            else:

                self._fail(
                    name,
                    (
                        f"Restricción esperada: "
                        f"{expected_constraint}. "
                        f"Restricción obtenida: "
                        f"{actual_constraint}"
                    ),
                )

        except Exception as exc:

            self._fail(
                name,
                (
                    "Excepción inesperada: "
                    f"{type(exc).__name__}: {exc}"
                ),
            )

        else:

            self._fail(
                name,
                "La operación debía ser rechazada.",
            )

    # ---------------------------------------------------
    # Esperar un error de dominio
    # ---------------------------------------------------

    def expect_domain_error(
        self,
        name: str,
        expected_code: ErrorCode,
        action: Callable[[], None],
    ) -> None:

        try:

            self._isolated(action)

        except DomainError as exc:

            actual_code = exc.code

            if actual_code == expected_code:

                self._pass(name)

            else:

                self._fail(
                    name,
                    (
                        f"Código esperado: {expected_code}. "
                        f"Código obtenido: {actual_code}"
                    ),
                )

        except Exception as exc:

            self._fail(
                name,
                f"{type(exc).__name__}: {exc}",
            )

        else:

            self._fail(
                name,
                "Se esperaba un DomainError.",
            )

    # ---------------------------------------------------
    # Mostrar resultado final
    # ---------------------------------------------------

    def summary(self) -> None:

        total = self.passed + self.failed

        print()

        print("=" * 65)

        print("RESULTADO DE LAS PRUEBAS")

        print("=" * 65)

        print(f"Total:     {total}")

        print(f"Exitosas:  {self.passed}")

        print(f"Fallidas:  {self.failed}")

        print("=" * 65)

        if self.failed == 0:

            print("TODAS LAS PRUEBAS SUPERADAS")

        else:

            print("EXISTEN PRUEBAS QUE DEBEN REVISARSE")

# -------------------------------------------------------
# Pruebas de creación y unicidad
# -------------------------------------------------------

def test_creation_and_uniqueness(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- CREACIÓN Y UNICIDAD ---")

    # ---------------------------------------------------
    # 1. Crear trabajo válido
    # ---------------------------------------------------

    def valid_job():

        job = build_print_job(data)

        db.add(job)

        db.flush()

        assert job.id is not None

        assert job.status == PrintJobStatus.PENDING

        assert job.next_attempt_at is not None

        assert job.created_at is not None

    runner.expect_success(
        "Crear PrintJob válido",
        valid_job,
    )

    # ---------------------------------------------------
    # 2. Duplicar operación y estación
    # ---------------------------------------------------

    def duplicate_operation_station():

        operation_id = uuid.uuid4()

        db.add(
            build_print_job(
                data,
                operation_id=operation_id,
            )
        )

        db.flush()

        db.add(
            build_print_job(
                data,
                operation_id=operation_id,
            )
        )

    runner.expect_integrity_error(
        "Rechazar operación duplicada por estación",
        "uq_print_job_operation_station",
        duplicate_operation_station,
    )

    # ---------------------------------------------------
    # 3. Misma operación en diferentes estaciones
    # ---------------------------------------------------

    def same_operation_different_stations():

        operation_id = uuid.uuid4()

        kitchen_job = build_print_job(
            data,
            operation_id=operation_id,
        )

        bar_payload = {
            **kitchen_job.payload,
            "station_id": data.bar_id,
            "station_name": "Barra",
        }

        bar_job = build_print_job(
            data,
            operation_id=operation_id,
            station_id=data.bar_id,
            payload=bar_payload,
        )

        db.add_all([
            kitchen_job,
            bar_job,
        ])

        db.flush()

        assert kitchen_job.id != bar_job.id

    runner.expect_success(
        "Misma operación en estaciones diferentes",
        same_operation_different_stations,
    )

# -------------------------------------------------------
# Pruebas de claves foráneas
# -------------------------------------------------------

def test_foreign_keys(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- CLAVES FORÁNEAS ---")

    cases = [

        (
            "Impresora inexistente",
            "fk_print_job_printer_per_restaurant",
            {"printer_id": -1},
        ),

        (
            "Estación inexistente",
            "fk_print_job_station_per_restaurant",
            {"station_id": -1},
        ),

        (
            "Orden inexistente",
            "fk_print_job_order_per_restaurant",
            {"order_id": -1},
        ),

        (
            "Usuario inexistente",
            "fk_print_job_user_per_restaurant",
            {"requested_by_id": -1},
        ),

        (
            "Trabajo original inexistente",
            "fk_print_job_reprint_per_restaurant",
            {"reprint_of_id": -1},
        ),

    ]

    for name, constraint, overrides in cases:

        runner.expect_integrity_error(
            name,
            constraint,
            lambda values=overrides: db.add(
                build_print_job(
                    data,
                    **values,
                )
            ),
        )


# -------------------------------------------------------
# Pruebas de restricciones CHECK
# -------------------------------------------------------

def test_check_constraints(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- RESTRICCIONES CHECK ---")

    cases = [

        (
            "Intentos negativos",
            "ck_print_job_attempts_non_negative",
            {"attempts": -1},
        ),

        (
            "Superar máximo de intentos",
            "ck_print_job_attempts_limit",
            {
                "attempts": 7,
                "max_attempts": 6,
            },
        ),

        (
            "Máximo de intentos igual a cero",
            "ck_print_job_max_attempts_positive",
            {"max_attempts": 0},
        ),

        (
            "Payload JSON de tipo lista",
            "ck_print_job_payload_object",
            {"payload": []},
        ),

        (
            "Payload JSON de tipo texto",
            "ck_print_job_payload_object",
            {"payload": "invalid payload"},
        ),

        (
            "Estado PROCESSING sin reserva",
            "ck_print_job_worker_claim",
            {
                "status": PrintJobStatus.PROCESSING,
            },
        ),

        (
            "Estado PENDING con worker asignado",
            "ck_print_job_worker_claim",
            {
                "worker_id": "TEST_WORKER",
            },
        ),

        (
            "Estado PENDING con claim_token",
            "ck_print_job_worker_claim",
            {
                "claim_token": uuid.uuid4(),
            },
        ),

        (
            "Estado SENT sin fecha de envío",
            "ck_print_job_sent_at",
            {
                "status": PrintJobStatus.SENT,
            },
        ),

    ]

    for name, constraint, overrides in cases:

        runner.expect_integrity_error(
            name,
            constraint,
            lambda values=overrides: db.add(
                build_print_job(
                    data,
                    **values,
                )
            ),
        )

    # ---------------------------------------------------
    # SENT con fecha de envío
    # ---------------------------------------------------

    def valid_sent_job():

        now = datetime.now(timezone.utc)

        db.add(
            build_print_job(
                data,
                status=PrintJobStatus.SENT,
                attempts=1,
                sent_at=now,
                finished_at=now,
            )
        )

    runner.expect_success(
        "Estado SENT con fecha de envío",
        valid_sent_job,
    )

    # ---------------------------------------------------
    # PROCESSING con reserva válida
    # ---------------------------------------------------

    runner.expect_success(
        "Estado PROCESSING con reserva válida",
        lambda: db.add(
            build_processing_job(data)
        ),
    )


# -------------------------------------------------------
# Pruebas de procesamiento por impresora
# -------------------------------------------------------

def test_printer_exclusivity(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- EXCLUSIVIDAD POR IMPRESORA ---")

    # ---------------------------------------------------
    # Varios trabajos pendientes en una impresora
    # ---------------------------------------------------

    def multiple_pending_jobs():

        db.add_all([
            build_print_job(data),
            build_print_job(data),
            build_print_job(data),
        ])

    runner.expect_success(
        "Varios trabajos PENDING en una impresora",
        multiple_pending_jobs,
    )

    # ---------------------------------------------------
    # Dos PROCESSING en una misma impresora
    # ---------------------------------------------------

    def same_printer_processing():

        db.add(
            build_processing_job(data)
        )

        db.flush()

        db.add(
            build_processing_job(
                data,
                worker_id="OTHER_WORKER",
            )
        )

    runner.expect_integrity_error(
        "Rechazar dos PROCESSING en una impresora",
        "uq_print_job_processing_per_printer",
        same_printer_processing,
    )

    # ---------------------------------------------------
    # PROCESSING en impresoras diferentes
    # ---------------------------------------------------

    def different_printers_processing():

        db.add_all([
            build_processing_job(
                data,
                printer_id=data.printer_1_id,
            ),

            build_processing_job(
                data,
                printer_id=data.printer_2_id,
                worker_id="OTHER_WORKER",
            ),
        ])

    runner.expect_success(
        "PROCESSING en impresoras diferentes",
        different_printers_processing,
    )

    # ---------------------------------------------------
    # Liberar impresora al finalizar un trabajo
    # ---------------------------------------------------

    def release_printer():

        first_job = build_processing_job(data)

        second_job = build_print_job(data)

        db.add_all([
            first_job,
            second_job,
        ])

        db.flush()

        # Finalizar primer trabajo.

        now = datetime.now(timezone.utc)

        first_job.status = PrintJobStatus.SENT

        first_job.sent_at = now

        first_job.finished_at = now

        first_job.worker_id = None

        first_job.claim_token = None

        db.flush()

        # Reservar el segundo trabajo.

        second_job.status = PrintJobStatus.PROCESSING

        second_job.attempts = 1

        second_job.worker_id = "TEST_WORKER"

        second_job.claim_token = uuid.uuid4()

        second_job.started_at = (
            datetime.now(timezone.utc)
        )

        db.flush()

    runner.expect_success(
        "Liberar impresora y reservar siguiente trabajo",
        release_printer,
    )


# -------------------------------------------------------
# Pruebas de reimpresión
# -------------------------------------------------------

def test_reprints(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- REIMPRESIONES ---")

    # ---------------------------------------------------
    # Crear una copia válida
    # ---------------------------------------------------

    def valid_reprint():

        original = build_print_job(data)

        db.add(original)

        db.flush()

        reprint = build_print_job(
            data,
            reprint_of_id=original.id,
            payload=original.payload,
        )

        db.add(reprint)

        db.flush()

        assert reprint.id != original.id

        assert reprint.reprint_of_id == original.id

        assert (
            reprint.operation_id
            != original.operation_id
        )

    runner.expect_success(
        "Crear una reimpresión válida",
        valid_reprint,
    )

    # ---------------------------------------------------
    # Reimpresión de sí misma
    # ---------------------------------------------------

    def self_reprint():

        job = build_print_job(data)

        db.add(job)

        db.flush()

        job.reprint_of_id = job.id

    runner.expect_integrity_error(
        "Rechazar reimpresión de sí misma",
        "ck_print_job_not_self_reprint",
        self_reprint,
    )


# -------------------------------------------------------
# Pruebas de aislamiento entre restaurantes
# -------------------------------------------------------

def test_tenant_isolation(
    runner: TestRunner,
    db: Session,
    restaurant_a: TestRestaurantData,
    restaurant_b: TestRestaurantData,
) -> None:

    print()
    print("--- AISLAMIENTO ENTRE RESTAURANTES ---")

    cases = [

        (
            "Impresora de otro restaurante",
            "fk_print_job_printer_per_restaurant",
            {
                "printer_id":
                    restaurant_b.printer_1_id,
            },
        ),

        (
            "Estación de otro restaurante",
            "fk_print_job_station_per_restaurant",
            {
                "station_id":
                    restaurant_b.kitchen_id,
            },
        ),

        (
            "Orden de otro restaurante",
            "fk_print_job_order_per_restaurant",
            {
                "order_id":
                    restaurant_b.order_id,
            },
        ),

        (
            "Usuario de otro restaurante",
            "fk_print_job_user_per_restaurant",
            {
                "requested_by_id":
                    restaurant_b.user_id,
            },
        ),

    ]

    for name, constraint, overrides in cases:

        runner.expect_integrity_error(
            name,
            constraint,
            lambda values=overrides: db.add(
                build_print_job(
                    restaurant_a,
                    **values,
                )
            ),
        )

    # ---------------------------------------------------
    # Reimprimir trabajo de otro restaurante
    # ---------------------------------------------------

    def cross_tenant_reprint():

        original = build_print_job(
            restaurant_b
        )

        db.add(original)

        db.flush()

        reprint = build_print_job(
            restaurant_a,
            reprint_of_id=original.id,
        )

        db.add(reprint)

    runner.expect_integrity_error(
        "Reimpresión de otro restaurante",
        "fk_print_job_reprint_per_restaurant",
        cross_tenant_reprint,
    )


# -------------------------------------------------------
# Pruebas de aislamiento en ProductionStation
# -------------------------------------------------------

def test_station_printer_isolation(
    runner: TestRunner,
    db: Session,
    restaurant_a: TestRestaurantData,
    restaurant_b: TestRestaurantData,
) -> None:

    print()
    print("--- AISLAMIENTO DE ESTACIONES ---")

    # ---------------------------------------------------
    # Nivel 1: restricción de PostgreSQL
    # ---------------------------------------------------

    def cross_tenant_station_printer():

        station = db.get(
            ProductionStation,
            restaurant_a.kitchen_id,
        )

        station.printer_id = (
            restaurant_b.printer_1_id
        )

        station.printer_enabled = True

    runner.expect_integrity_error(
        "PostgreSQL rechaza impresora de otro restaurante",
        "fk_station_printer_per_restaurant",
        cross_tenant_station_printer,
    )

    # ---------------------------------------------------
    # Nivel 2: regla de negocio del servicio
    # ---------------------------------------------------

    def cross_tenant_station_service():

        service = StationService(db)

        service.update_station(
            restaurant_id=restaurant_a.restaurant_id,
            station_id=restaurant_a.kitchen_id,
            data=StationUpdate(
                printer_id=restaurant_b.printer_1_id,
                printer_enabled=True,
            ),
        )

    runner.expect_domain_error(
        "StationService rechaza impresora de otro restaurante",
        ErrorCode.PRINTER_NOT_FOUND,
        cross_tenant_station_service,
    )

    # ---------------------------------------------------
    # Intentar acceder a estación de otro restaurante
    # ---------------------------------------------------

    def cross_tenant_station_access():

        service = StationService(db)

        service.get_station(
            restaurant_id=restaurant_a.restaurant_id,
            station_id=restaurant_b.kitchen_id,
        )

    runner.expect_domain_error(
        "StationService rechaza estación de otro restaurante",
        ErrorCode.STATION_NOT_FOUND,
        cross_tenant_station_access,
    )


# -------------------------------------------------------
# Programa principal
# -------------------------------------------------------

def main() -> int:

    print("=" * 65)

    print("MARCHA - PRUEBAS DE INTEGRIDAD DE PRINTJOB")

    print("=" * 65)

    with SessionLocal() as db:

        runner = TestRunner(db)

        try:

            # -------------------------------------------
            # Crear recursos temporales
            # -------------------------------------------

            restaurant_a = create_test_restaurant(
                db,
                "A",
            )

            restaurant_b = create_test_restaurant(
                db,
                "B",
            )

            print()

            print(
                "Restaurante A:",
                restaurant_a.restaurant_id,
            )

            print(
                "Restaurante B:",
                restaurant_b.restaurant_id,
            )

            print()

            print("Datos temporales creados correctamente")

            # -------------------------------------------
            # Ejecutar pruebas
            # -------------------------------------------

            test_creation_and_uniqueness(
                runner,
                db,
                restaurant_a,
            )

            test_foreign_keys(
                runner,
                db,
                restaurant_a,
            )

            test_check_constraints(
                runner,
                db,
                restaurant_a,
            )

            test_printer_exclusivity(
                runner,
                db,
                restaurant_a,
            )

            test_reprints(
                runner,
                db,
                restaurant_a,
            )

            test_tenant_isolation(
                runner,
                db,
                restaurant_a,
                restaurant_b,
            )

            test_station_printer_isolation(
                runner,
                db,
                restaurant_a,
                restaurant_b,
            )

        finally:

            # -------------------------------------------
            # Revertir todos los registros temporales
            # -------------------------------------------

            db.rollback()

            print()

            print(
                "ROLLBACK FINAL: "
                "datos temporales revertidos"
            )

        runner.summary()

        return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())