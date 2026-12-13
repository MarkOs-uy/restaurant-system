import uuid

from datetime import datetime, timezone

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from unittest.mock import patch

import app.models

from app.db.session import SessionLocal

from app.models.enums import (
    KitchenTicketType,
    PrintJobStatus,
)

from app.models.print_job import PrintJob
from app.models.printer import Printer
from app.models.production_station import ProductionStation

from app.schemas.kitchen_ticket import (
    KitchenTicketData,
    KitchenTicketItem,
)

from app.schemas.print_job import (
    PrintJobResponse,
    PrintJobDetailResponse,
)

from app.domain.printing.print_job_service import (
    PrintJobService,
)

from app.domain.errors.error_codes import ErrorCode

from test_print_job_model_manual import (
    TestRunner,
    TestRestaurantData,
    create_test_restaurant,
)


# -------------------------------------------------------
# Construir instantánea de prueba
# -------------------------------------------------------

def build_ticket(
    data: TestRestaurantData,
    **overrides,
) -> KitchenTicketData:

    values = {
        "restaurant_id": data.restaurant_id,
        "restaurant_name": data.restaurant_name,
        "order_id": data.order_id,
        "table_number": data.table_number,
        "station_id": data.kitchen_id,
        "station_name": "Cocina",
        "ticket_type": KitchenTicketType.NEW_ORDER,
        "sent_at": datetime.now(timezone.utc),
        "sent_by_id": data.user_id,
        "sent_by_username": data.username,
        "items": (
            KitchenTicketItem(
                order_item_id=1,
                product_name="Milanesa napolitana",
                quantity=2,
                notes="Sin cebolla",
            ),
        ),
    }

    values.update(overrides)

    return KitchenTicketData.model_validate(
        values
    )


# -------------------------------------------------------
# Configurar estación de prueba
# -------------------------------------------------------

def configure_station(
    db: Session,
    data: TestRestaurantData,
    enabled: bool = True,
    printer_active: bool = True,
    assigned: bool = True,
) -> None:

    station = db.get(
        ProductionStation,
        data.kitchen_id,
    )

    printer = db.get(
        Printer,
        data.printer_1_id,
    )

    station.printer_id = (
        printer.id if assigned else None
    )

    station.printer_enabled = enabled

    printer.active = printer_active

    db.flush()


# -------------------------------------------------------
# Contar trabajos de un restaurante
# -------------------------------------------------------

def count_jobs(
    db: Session,
    restaurant_id: int,
) -> int:

    stmt = (
        select(func.count(PrintJob.id))
        .where(
            PrintJob.restaurant_id == restaurant_id
        )
    )

    return db.execute(stmt).scalar_one()

# -------------------------------------------------------
# Pruebas de creación de trabajos
# -------------------------------------------------------

def test_enqueue(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- CREACIÓN DE TRABAJOS ---")

    service = PrintJobService(db)

    # ---------------------------------------------------
    # 1. Crear trabajo pendiente
    # ---------------------------------------------------

    def create_pending():

        configure_station(db, data)

        ticket = build_ticket(data)

        operation_id = uuid.uuid4()

        job = service.enqueue(
            restaurant_id=data.restaurant_id,
            operation_id=operation_id,
            ticket=ticket,
        )

        assert job is not None

        assert job.id is not None

        assert job.status == PrintJobStatus.PENDING

        assert job.attempts == 0

        assert job.max_attempts == 6

        assert job.printer_id == data.printer_1_id

        assert job.operation_id == operation_id

        assert job.payload == ticket.model_dump(
            mode="json"
        )

        assert count_jobs(
            db,
            data.restaurant_id,
        ) == 1

    runner.expect_success(
        "Crear trabajo PENDING",
        create_pending,
    )

    # ---------------------------------------------------
    # 2. Estación sin impresora
    # ---------------------------------------------------

    def station_without_printer():

        configure_station(
            db,
            data,
            enabled=False,
            assigned=False,
        )

        job = service.enqueue(
            data.restaurant_id,
            uuid.uuid4(),
            build_ticket(data),
        )

        assert job is None

        assert count_jobs(
            db,
            data.restaurant_id,
        ) == 0

    runner.expect_success(
        "Estación sin impresora no genera trabajo",
        station_without_printer,
    )

    # ---------------------------------------------------
    # 3. Impresión deshabilitada
    # ---------------------------------------------------

    def printing_disabled():

        configure_station(
            db,
            data,
            enabled=False,
        )

        job = service.enqueue(
            data.restaurant_id,
            uuid.uuid4(),
            build_ticket(data),
        )

        assert job is None

        assert count_jobs(
            db,
            data.restaurant_id,
        ) == 0

    runner.expect_success(
        "Impresión deshabilitada no genera trabajo",
        printing_disabled,
    )

    # ---------------------------------------------------
    # 4. Impresora inactiva
    # ---------------------------------------------------

    def printer_inactive():

        configure_station(
            db,
            data,
            enabled=True,
            printer_active=False,
        )

        job = service.enqueue(
            data.restaurant_id,
            uuid.uuid4(),
            build_ticket(data),
        )

        assert job is not None

        assert job.status == PrintJobStatus.BLOCKED

        assert job.attempts == 0

        assert (
            job.last_error_code
            == ErrorCode.PRINTER_INACTIVE.value
        )

        assert count_jobs(
            db,
            data.restaurant_id,
        ) == 1

    runner.expect_success(
        "Impresora inactiva genera trabajo BLOCKED",
        printer_inactive,
    )

# -------------------------------------------------------
# Pruebas de idempotencia
# -------------------------------------------------------

def test_idempotency(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- IDEMPOTENCIA ---")

    service = PrintJobService(db)

    # ---------------------------------------------------
    # 5. Repetir exactamente la misma operación
    # ---------------------------------------------------

    def same_operation():

        configure_station(db, data)

        operation_id = uuid.uuid4()

        ticket = build_ticket(data)

        first_job = service.enqueue(
            data.restaurant_id,
            operation_id,
            ticket,
        )

        second_job = service.enqueue(
            data.restaurant_id,
            operation_id,
            ticket,
        )

        assert first_job is not None

        assert second_job is not None

        assert first_job.id == second_job.id

        assert count_jobs(
            db,
            data.restaurant_id,
        ) == 1

    runner.expect_success(
        "Misma operación devuelve el mismo trabajo",
        same_operation,
    )

    # ---------------------------------------------------
    # 6. Misma operación con contenido diferente
    # ---------------------------------------------------

    def conflicting_operation():

        configure_station(db, data)

        operation_id = uuid.uuid4()

        ticket = build_ticket(data)

        service.enqueue(
            data.restaurant_id,
            operation_id,
            ticket,
        )

        changed_ticket = (
            KitchenTicketData.model_validate({
                **ticket.model_dump(mode="python"),
                "items": [
                    {
                        "order_item_id": 1,
                        "product_name": "Milanesa napolitana",
                        "quantity": 5,
                        "notes": "Sin cebolla",
                    }
                ],
            })
        )

        service.enqueue(
            data.restaurant_id,
            operation_id,
            changed_ticket,
        )

    runner.expect_domain_error(
        "Rechazar conflicto de idempotencia",
        ErrorCode.PRINT_JOB_IDEMPOTENCY_CONFLICT,
        conflicting_operation,
    )

    # ---------------------------------------------------
    # 7. Cambiar impresora después de crear el trabajo
    # ---------------------------------------------------

    def preserve_original_destination():

        configure_station(db, data)

        operation_id = uuid.uuid4()

        ticket = build_ticket(data)

        first_job = service.enqueue(
            data.restaurant_id,
            operation_id,
            ticket,
        )

        assert first_job is not None

        station = db.get(
            ProductionStation,
            data.kitchen_id,
        )

        station.printer_id = data.printer_2_id

        db.flush()

        second_job = service.enqueue(
            data.restaurant_id,
            operation_id,
            ticket,
        )

        assert second_job is not None

        assert first_job.id == second_job.id

        assert (
            second_job.printer_id
            == data.printer_1_id
        )

        assert count_jobs(
            db,
            data.restaurant_id,
        ) == 1

    runner.expect_success(
        "Repetición conserva impresora original",
        preserve_original_destination,
    )

    # ---------------------------------------------------
    # 8. Repetir después de deshabilitar impresión
    # ---------------------------------------------------

    def preserve_existing_job():

        configure_station(db, data)

        operation_id = uuid.uuid4()

        ticket = build_ticket(data)

        first_job = service.enqueue(
            data.restaurant_id,
            operation_id,
            ticket,
        )

        assert first_job is not None

        station = db.get(
            ProductionStation,
            data.kitchen_id,
        )

        station.printer_enabled = False

        db.flush()

        second_job = service.enqueue(
            data.restaurant_id,
            operation_id,
            ticket,
        )

        assert second_job is not None

        assert first_job.id == second_job.id

    runner.expect_success(
        "Deshabilitar impresión conserva trabajo existente",
        preserve_existing_job,
    )

    # ---------------------------------------------------
    # 9. Misma operación en dos estaciones
    # ---------------------------------------------------

    def multiple_stations():

        configure_station(db, data)

        bar = db.get(
            ProductionStation,
            data.bar_id,
        )

        bar.printer_id = data.printer_1_id

        bar.printer_enabled = True

        db.flush()

        operation_id = uuid.uuid4()

        kitchen_ticket = build_ticket(data)

        bar_ticket = build_ticket(
            data,
            station_id=data.bar_id,
            station_name="Barra",
            items=(
                KitchenTicketItem(
                    order_item_id=2,
                    product_name="Cerveza",
                    quantity=2,
                ),
            ),
        )

        kitchen_job = service.enqueue(
            data.restaurant_id,
            operation_id,
            kitchen_ticket,
        )

        bar_job = service.enqueue(
            data.restaurant_id,
            operation_id,
            bar_ticket,
        )

        assert kitchen_job is not None

        assert bar_job is not None

        assert kitchen_job.id != bar_job.id

        assert (
            kitchen_job.printer_id
            == bar_job.printer_id
        )

        assert count_jobs(
            db,
            data.restaurant_id,
        ) == 2

    runner.expect_success(
        "Misma operación genera trabajos por estación",
        multiple_stations,
    )

# -------------------------------------------------------
# Pruebas de validación y aislamiento
# -------------------------------------------------------

def test_validation(
    runner: TestRunner,
    db: Session,
    data_a: TestRestaurantData,
    data_b: TestRestaurantData,
) -> None:

    print()
    print("--- VALIDACIONES Y AISLAMIENTO ---")

    service = PrintJobService(db)

    # ---------------------------------------------------
    # 10. Restaurante incorrecto en la instantánea
    # ---------------------------------------------------

    runner.expect_domain_error(
        "Rechazar restaurante incorrecto en payload",
        ErrorCode.PRINT_JOB_INVALID_PAYLOAD,
        lambda: service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            build_ticket(data_b),
        ),
    )

    # ---------------------------------------------------
    # 11. Estación de otro restaurante
    # ---------------------------------------------------

    runner.expect_domain_error(
        "Rechazar estación de otro restaurante",
        ErrorCode.STATION_NOT_FOUND,
        lambda: service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            build_ticket(
                data_a,
                station_id=data_b.kitchen_id,
            ),
        ),
    )

    # ---------------------------------------------------
    # 12. Orden de otro restaurante
    # ---------------------------------------------------

    def foreign_order():

        configure_station(db, data_a)

        service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            build_ticket(
                data_a,
                order_id=data_b.order_id,
            ),
        )

    runner.expect_domain_error(
        "Rechazar orden de otro restaurante",
        ErrorCode.ORDER_NOT_FOUND,
        foreign_order,
    )

    # ---------------------------------------------------
    # 13. Usuario de otro restaurante
    # ---------------------------------------------------

    def foreign_user():

        configure_station(db, data_a)

        service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            build_ticket(
                data_a,
                sent_by_id=data_b.user_id,
            ),
        )

    runner.expect_domain_error(
        "Rechazar usuario de otro restaurante",
        ErrorCode.USER_NOT_FOUND,
        foreign_user,
    )

    # ---------------------------------------------------
    # 14. Ítems duplicados
    # ---------------------------------------------------

    def duplicated_items():

        ticket = build_ticket(data_a)

        invalid_ticket = (
            KitchenTicketData.model_validate({
                **ticket.model_dump(mode="python"),
                "items": [
                    ticket.items[0],
                    ticket.items[0],
                ],
            })
        )

        service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            invalid_ticket,
        )

    runner.expect_domain_error(
        "Rechazar ítems duplicados en payload",
        ErrorCode.PRINT_JOB_INVALID_PAYLOAD,
        duplicated_items,
    )

    # ---------------------------------------------------
    # 15. Acceso a trabajo de otro restaurante
    # ---------------------------------------------------

    def foreign_job():

        configure_station(db, data_b)

        job = service.enqueue(
            data_b.restaurant_id,
            uuid.uuid4(),
            build_ticket(data_b),
        )

        assert job is not None

        service.get_job(
            restaurant_id=data_a.restaurant_id,
            job_id=job.id,
        )

    runner.expect_domain_error(
        "Rechazar acceso a trabajo de otro restaurante",
        ErrorCode.PRINT_JOB_NOT_FOUND,
        foreign_job,
    )

# -------------------------------------------------------
# Pruebas de consultas
# -------------------------------------------------------

def test_queries(
    runner: TestRunner,
    db: Session,
    data_a: TestRestaurantData,
    data_b: TestRestaurantData,
) -> None:

    print()
    print("--- CONSULTAS Y FILTROS ---")

    service = PrintJobService(db)

    # ---------------------------------------------------
    # 16. Obtener trabajo y validar schemas
    # ---------------------------------------------------

    def get_existing_job():

        configure_station(db, data_a)

        ticket = build_ticket(data_a)

        job = service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            ticket,
        )

        assert job is not None

        retrieved = service.get_job(
            data_a.restaurant_id,
            job.id,
        )

        assert retrieved.id == job.id

        summary = (
            PrintJobResponse.model_validate(
                retrieved
            )
        )

        detail = (
            PrintJobDetailResponse.model_validate(
                retrieved
            )
        )

        assert summary.id == job.id

        assert detail.payload == ticket

        assert "payload" not in summary.model_dump()

        assert "claim_token" not in detail.model_dump()

    runner.expect_success(
        "Obtener trabajo y validar schemas de respuesta",
        get_existing_job,
    )

    # ---------------------------------------------------
    # 17. Listar únicamente trabajos propios
    # ---------------------------------------------------

    def list_own_jobs():

        configure_station(db, data_a)

        configure_station(db, data_b)

        job_a = service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            build_ticket(data_a),
        )

        service.enqueue(
            data_b.restaurant_id,
            uuid.uuid4(),
            build_ticket(data_b),
        )

        jobs = service.list_jobs(
            restaurant_id=data_a.restaurant_id,
        )

        assert job_a is not None

        assert len(jobs) == 1

        assert jobs[0].id == job_a.id

    runner.expect_success(
        "Listado aislado por restaurante",
        list_own_jobs,
    )

    # ---------------------------------------------------
    # 18. Filtrar por estado
    # ---------------------------------------------------

    def filter_status():

        configure_station(db, data_a)

        pending_job = service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            build_ticket(data_a),
        )

        configure_station(
            db,
            data_a,
            printer_active=False,
        )

        blocked_job = service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            build_ticket(data_a),
        )

        pending = service.list_jobs(
            restaurant_id=data_a.restaurant_id,
            status=PrintJobStatus.PENDING,
        )

        blocked = service.list_jobs(
            restaurant_id=data_a.restaurant_id,
            status=PrintJobStatus.BLOCKED,
        )

        assert pending_job is not None

        assert blocked_job is not None

        assert len(pending) == 1

        assert len(blocked) == 1

        assert pending[0].id == pending_job.id

        assert blocked[0].id == blocked_job.id

    runner.expect_success(
        "Filtrar trabajos por estado",
        filter_status,
    )

    # ---------------------------------------------------
    # 19. Paginación
    # ---------------------------------------------------

    def pagination():

        configure_station(db, data_a)

        created_ids = []

        for _ in range(5):

            job = service.enqueue(
                data_a.restaurant_id,
                uuid.uuid4(),
                build_ticket(data_a),
            )

            assert job is not None

            created_ids.append(job.id)

        first_page = service.list_jobs(
            restaurant_id=data_a.restaurant_id,
            limit=2,
            offset=0,
        )

        second_page = service.list_jobs(
            restaurant_id=data_a.restaurant_id,
            limit=2,
            offset=2,
        )

        third_page = service.list_jobs(
            restaurant_id=data_a.restaurant_id,
            limit=2,
            offset=4,
        )

        result_ids = [
            job.id
            for job in (
                first_page
                + second_page
                + third_page
            )
        ]

        assert result_ids == sorted(
            created_ids,
            reverse=True,
        )

    runner.expect_success(
        "Listado ordenado y paginado",
        pagination,
    )

    # ---------------------------------------------------
    # 20. Filtrar por impresora, estación y orden
    # ---------------------------------------------------

    def filter_related_resources():

        configure_station(db, data_a)

        bar = db.get(
            ProductionStation,
            data_a.bar_id,
        )

        bar.printer_id = data_a.printer_2_id

        bar.printer_enabled = True

        db.flush()

        kitchen_job = service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            build_ticket(data_a),
        )

        bar_job = service.enqueue(
            data_a.restaurant_id,
            uuid.uuid4(),
            build_ticket(
                data_a,
                station_id=data_a.bar_id,
                station_name="Barra",
            ),
        )

        assert kitchen_job is not None

        assert bar_job is not None

        by_printer = service.list_jobs(
            restaurant_id=data_a.restaurant_id,
            printer_id=data_a.printer_1_id,
        )

        by_station = service.list_jobs(
            restaurant_id=data_a.restaurant_id,
            station_id=data_a.bar_id,
        )

        by_order = service.list_jobs(
            restaurant_id=data_a.restaurant_id,
            order_id=data_a.order_id,
        )

        assert len(by_printer) == 1

        assert by_printer[0].id == kitchen_job.id

        assert len(by_station) == 1

        assert by_station[0].id == bar_job.id

        assert len(by_order) == 2

    runner.expect_success(
        "Filtrar por impresora, estación y orden",
        filter_related_resources,
    )

# -------------------------------------------------------
# Pruebas transaccionales
# -------------------------------------------------------

def test_transaction(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- COMPORTAMIENTO TRANSACCIONAL ---")

    service = PrintJobService(db)

    # ---------------------------------------------------
    # 21. El servicio no realiza commit ni rollback
    # ---------------------------------------------------

    def no_transaction_control():

        configure_station(db, data)

        with (
            patch.object(db, "commit") as commit_mock,
            patch.object(db, "rollback") as rollback_mock,
        ):

            job = service.enqueue(
                data.restaurant_id,
                uuid.uuid4(),
                build_ticket(data),
            )

            assert job is not None

            commit_mock.assert_not_called()

            rollback_mock.assert_not_called()

    runner.expect_success(
        "enqueue no realiza commit ni rollback",
        no_transaction_control,
    )

    # ---------------------------------------------------
    # 22. El trabajo no es visible antes del commit
    # ---------------------------------------------------

    def uncommitted_job_visibility():

        configure_station(db, data)

        job = service.enqueue(
            data.restaurant_id,
            uuid.uuid4(),
            build_ticket(data),
        )

        assert job is not None

        job_id = job.id

        with SessionLocal() as other_db:

            other_job = other_db.get(
                PrintJob,
                job_id,
            )

            assert other_job is None

        assert db.get(
            PrintJob,
            job_id,
        ) is not None

    runner.expect_success(
        "Trabajo no visible desde otra sesión sin commit",
        uncommitted_job_visibility,
    )

    # ---------------------------------------------------
    # 23. Rollback elimina el trabajo creado
    # ---------------------------------------------------

    def rollback_created_job():

        configure_station(db, data)

        savepoint = db.begin_nested()

        try:

            job = service.enqueue(
                data.restaurant_id,
                uuid.uuid4(),
                build_ticket(data),
            )

            assert job is not None, (
                "enqueue no devolvió un trabajo"
            )

            job_id = job.id

            before_count = count_jobs(
                db,
                data.restaurant_id,
            )

            print(
                "        Trabajos antes del rollback:",
                before_count,
            )

            assert before_count == 1, (
                f"Se esperaba 1 trabajo, "
                f"se encontraron {before_count}"
            )

        finally:

            savepoint.rollback()

        # -----------------------------------------------
        # Comprobar mapa de identidad
        # -----------------------------------------------

        cached_job = db.get(
            PrintJob,
            job_id,
        )

        print(
            "        Session.get devuelve objeto:",
            cached_job is not None,
        )

        # -----------------------------------------------
        # Consultar directamente PostgreSQL
        # -----------------------------------------------

        persisted_job_id = db.execute(
            select(PrintJob.id).where(
                PrintJob.id == job_id,
                PrintJob.restaurant_id
                == data.restaurant_id,
            )
        ).scalar_one_or_none()

        after_count = count_jobs(
            db,
            data.restaurant_id,
        )

        print(
            "        ID encontrado en PostgreSQL:",
            persisted_job_id,
        )

        print(
            "        Trabajos después del rollback:",
            after_count,
        )

        assert persisted_job_id is None, (
            "El registro sigue existiendo en PostgreSQL"
        )

        assert after_count == 0, (
            f"Se esperaban 0 trabajos, "
            f"se encontraron {after_count}"
        )

    runner.expect_success(
        "Rollback elimina trabajo no confirmado",
        rollback_created_job,
    )

# -------------------------------------------------------
# Programa principal
# -------------------------------------------------------

def main() -> int:

    print("=" * 65)

    print("MARCHA - PRUEBAS DE PRINT JOB SERVICE")

    print("=" * 65)

    with SessionLocal() as db:

        runner = TestRunner(db)

        try:

            restaurant_a = create_test_restaurant(
                db,
                "A",
            )

            restaurant_b = create_test_restaurant(
                db,
                "B",
            )

            print()

            print("Datos temporales creados correctamente")

            test_enqueue(
                runner,
                db,
                restaurant_a,
            )

            test_idempotency(
                runner,
                db,
                restaurant_a,
            )

            test_validation(
                runner,
                db,
                restaurant_a,
                restaurant_b,
            )

            test_queries(
                runner,
                db,
                restaurant_a,
                restaurant_b,
            )

            test_transaction(
                runner,
                db,
                restaurant_a,
            )

        finally:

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