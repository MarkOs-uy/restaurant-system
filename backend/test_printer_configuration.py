import os

from datetime import timedelta

from tempfile import TemporaryDirectory

from unittest.mock import Mock, patch

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select, func

from app.db.session import SessionLocal

from app.models.printer import Printer
from app.models.print_job import PrintJob

from app.models.enums import PrintJobStatus

from app.schemas.printer import PrinterUpdate

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode

from app.domain.printers.printer_service import (
    PrinterService,
)

from app.infrastructure.printing.printer_lock import (
    PrinterLock,
)

from test_print_job_model_manual import (
    TestRestaurantData,
    create_test_restaurant,
)

from test_print_queue_concurrency import (
    ConcurrencyTestRunner,
    ensure_empty_database,
    configure_transaction,
    prepare_jobs,
    claim_and_commit,
    finish_claim,
    cleanup_restaurant,
    read_job,
)


NEW_HOST = "192.0.2.50"

WORKER_ID = "CONFIGURATION_TEST_WORKER"


# -------------------------------------------------------
# Consultar configuración persistida
# -------------------------------------------------------

def read_printer(printer_id: int) -> dict:

    with SessionLocal() as db:

        configure_transaction(db)

        printer = db.get(
            Printer,
            printer_id,
        )

        assert printer is not None

        return {
            "id": printer.id,
            "restaurant_id": printer.restaurant_id,
            "name": printer.name,
            "host": printer.host,
            "port": printer.port,
            "active": printer.active,
            "encoding": printer.encoding,
            "chars_per_line": printer.chars_per_line,
        }


# -------------------------------------------------------
# Actualizar impresora
# -------------------------------------------------------

def update_printer(
    data: TestRestaurantData,
    printer_id: int | None = None,
    **changes,
) -> dict:

    if printer_id is None:

        printer_id = data.printer_1_id

    with SessionLocal() as db:

        configure_transaction(db)

        service = PrinterService(db)

        service.update_printer(
            restaurant_id=data.restaurant_id,
            printer_id=printer_id,
            data=PrinterUpdate(**changes),
        )

    return read_printer(printer_id)


# -------------------------------------------------------
# Activar / desactivar mediante métodos específicos
# -------------------------------------------------------

def set_active(
    data: TestRestaurantData,
    active: bool,
) -> dict:

    with SessionLocal() as db:

        configure_transaction(db)

        service = PrinterService(db)

        if active:

            service.activate_printer(
                data.restaurant_id,
                data.printer_1_id,
            )

        else:

            service.deactivate_printer(
                data.restaurant_id,
                data.printer_1_id,
            )

    return read_printer(
        data.printer_1_id
    )


# -------------------------------------------------------
# Esperar error de dominio
# -------------------------------------------------------

def expect_error(action, expected_code):

    try:

        action()

    except DomainError as exc:

        assert exc.code == expected_code, (
            f"Se esperaba {expected_code}, "
            f"se obtuvo {exc.code}"
        )

    else:

        raise AssertionError(
            f"No se produjo el error {expected_code}"
        )


# -------------------------------------------------------
# Cambiar estado directamente para preparar escenarios
# -------------------------------------------------------

def force_job_status(
    job_id: int,
    status: PrintJobStatus,
) -> None:

    with SessionLocal.begin() as db:

        configure_transaction(db)

        job = db.get(
            PrintJob,
            job_id,
        )

        assert job is not None

        now = db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

        job.status = status

        job.worker_id = None

        job.claim_token = None

        job.sent_at = None

        job.finished_at = None

        if status == PrintJobStatus.SENT:

            job.sent_at = now

            job.finished_at = now

        elif status in (
            PrintJobStatus.DISCARDED,
            PrintJobStatus.FAILED,
            PrintJobStatus.UNCERTAIN,
        ):

            job.finished_at = now

        if status == PrintJobStatus.RETRY_WAIT:

            job.next_attempt_at = (
                now + timedelta(hours=1)
            )

        db.flush()

# -------------------------------------------------------
# 1. Cambio técnico sin trabajos pendientes
# -------------------------------------------------------

def test_technical_change(data):

    printer = update_printer(
        data,
        host=NEW_HOST,
        chars_per_line=42,
    )

    assert printer["host"] == NEW_HOST

    assert printer["chars_per_line"] == 42


# -------------------------------------------------------
# 2. Trabajos no resueltos impiden cambios técnicos
# -------------------------------------------------------

def test_unresolved_jobs(data):

    job_id = prepare_jobs(data)[0]

    original = read_printer(
        data.printer_1_id
    )

    statuses = (

        PrintJobStatus.PENDING,

        PrintJobStatus.RETRY_WAIT,

        PrintJobStatus.BLOCKED,

        PrintJobStatus.FAILED,

        PrintJobStatus.UNCERTAIN,

    )

    for status in statuses:

        force_job_status(
            job_id,
            status,
        )

        expect_error(
            lambda: update_printer(
                data,
                host=NEW_HOST,
            ),
            ErrorCode.PRINTER_HAS_UNRESOLVED_JOBS,
        )

        current = read_printer(
            data.printer_1_id
        )

        assert current["host"] == original["host"]

        assert read_job(job_id)["status"] == status

        print(
            f"        {status.value}: cambio rechazado"
        )

    # PROCESSING requiere una reserva válida.

    force_job_status(
        job_id,
        PrintJobStatus.PENDING,
    )

    with SessionLocal.begin() as db:

        configure_transaction(db)

        job = db.get(PrintJob, job_id)

        job.next_attempt_at = db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.job_id == job_id

    expect_error(
        lambda: update_printer(
            data,
            host=NEW_HOST,
        ),
        ErrorCode.PRINTER_HAS_UNRESOLVED_JOBS,
    )

    assert (
        read_printer(data.printer_1_id)["host"]
        == original["host"]
    )

    assert (
        read_job(job_id)["claim_token"]
        == claim.claim_token
    )

    print(
        "        PROCESSING: cambio rechazado"
    )


# -------------------------------------------------------
# 3. Trabajos resueltos no impiden cambios técnicos
# -------------------------------------------------------

def test_resolved_jobs(data):

    job_ids = prepare_jobs(
        data,
        quantity=2,
    )

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.job_id == job_ids[0]

    finish_claim(claim)

    force_job_status(
        job_ids[1],
        PrintJobStatus.DISCARDED,
    )

    printer = update_printer(
        data,
        host=NEW_HOST,
    )

    assert printer["host"] == NEW_HOST

    assert (
        read_job(job_ids[0])["status"]
        == PrintJobStatus.SENT
    )

    assert (
        read_job(job_ids[1])["status"]
        == PrintJobStatus.DISCARDED
    )

# -------------------------------------------------------
# 4. Renombrar con trabajo PROCESSING
# -------------------------------------------------------

def test_rename_during_processing(data):

    job_id = prepare_jobs(data)[0]

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    printer = update_printer(
        data,
        name="Cocina principal",
    )

    assert (
        printer["name"]
        == "Cocina principal"
    )

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.PROCESSING
    )

    assert (
        job["claim_token"]
        == claim.claim_token
    )


# -------------------------------------------------------
# 5. Valores iguales no representan cambios
# -------------------------------------------------------

def test_no_effective_changes(data):

    prepare_jobs(data)

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    original = read_printer(
        data.printer_1_id
    )

    printer = update_printer(
        data,
        name="Cocina renovada",
        host=original["host"],
        port=original["port"],
        active=original["active"],
    )

    assert (
        printer["name"]
        == "Cocina renovada"
    )

    assert printer["host"] == original["host"]

    assert printer["port"] == original["port"]

    assert printer["active"] == original["active"]

    # Activar una impresora que ya está activa
    # tampoco debe producir un conflicto.

    assert set_active(
        data,
        active=True,
    )["active"] is True


# -------------------------------------------------------
# 6. Desactivar con trabajos pendientes
# -------------------------------------------------------

def test_deactivate_with_pending(data):

    job_id = prepare_jobs(data)[0]

    printer = set_active(
        data,
        active=False,
    )

    assert printer["active"] is False

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.PENDING
    )

    # El trabajador detectará la impresora inactiva
    # y bloqueará el trabajo sin consumir intento.

    assert claim_and_commit(WORKER_ID) is None

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.BLOCKED
    )

    assert job["attempts"] == 0

    # Reactivar la impresora no desbloquea
    # automáticamente trabajos BLOCKED.

    assert set_active(
        data,
        active=True,
    )["active"] is True

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.BLOCKED
    )


# -------------------------------------------------------
# 7. Impedir desactivación durante procesamiento
# -------------------------------------------------------

def test_deactivate_during_processing(data):

    job_id = prepare_jobs(data)[0]

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    # Probar endpoint específico mediante su servicio.

    expect_error(
        lambda: set_active(
            data,
            active=False,
        ),
        ErrorCode.PRINTER_HAS_PROCESSING_JOBS,
    )

    # Probar también la actualización general.

    expect_error(
        lambda: update_printer(
            data,
            active=False,
        ),
        ErrorCode.PRINTER_HAS_PROCESSING_JOBS,
    )

    assert (
        read_printer(data.printer_1_id)["active"]
        is True
    )

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.PROCESSING
    )

    assert (
        job["claim_token"]
        == claim.claim_token
    )

    # Al finalizar la reserva, debe permitirse
    # la desactivación.

    finish_claim(claim)

    assert set_active(
        data,
        active=False,
    )["active"] is False

# -------------------------------------------------------
# 8. Configuración bloqueada impide modificaciones
# -------------------------------------------------------

def test_configuration_busy(data):

    lock = PrinterLock.from_env()

    original = read_printer(
        data.printer_1_id
    )

    with lock.acquire_configuration(
        data.printer_1_id
    ):

        expect_error(
            lambda: update_printer(
                data,
                host=NEW_HOST,
            ),
            ErrorCode.PRINTER_BUSY,
        )

        expect_error(
            lambda: set_active(
                data,
                active=False,
            ),
            ErrorCode.PRINTER_BUSY,
        )

    current = read_printer(
        data.printer_1_id
    )

    assert current == original

    # Después de liberar, permite modificar.

    printer = update_printer(
        data,
        host=NEW_HOST,
    )

    assert printer["host"] == NEW_HOST


# -------------------------------------------------------
# 9. Renombrar con configuración bloqueada
# -------------------------------------------------------

def test_rename_with_configuration_lock(data):

    lock = PrinterLock.from_env()

    with lock.acquire_configuration(
        data.printer_1_id
    ):

        printer = update_printer(
            data,
            name="Cocina nueva",
        )

        assert (
            printer["name"]
            == "Cocina nueva"
        )


# -------------------------------------------------------
# 10. Configuraciones independientes
# -------------------------------------------------------

def test_other_printer_available(data):

    lock = PrinterLock.from_env()

    with lock.acquire_configuration(
        data.printer_1_id
    ):

        printer = update_printer(
            data,
            printer_id=data.printer_2_id,
            host=NEW_HOST,
        )

        assert printer["host"] == NEW_HOST


# -------------------------------------------------------
# 11. Aislamiento entre restaurantes
# -------------------------------------------------------

def test_restaurant_isolation(data):

    other_data = None

    try:

        with SessionLocal.begin() as db:

            configure_transaction(db)

            other_data = create_test_restaurant(
                db,
                "CONCURRENCY",
            )

        original = read_printer(
            other_data.printer_1_id
        )

        expect_error(
            lambda: update_printer(
                data,
                printer_id=other_data.printer_1_id,
                host=NEW_HOST,
            ),
            ErrorCode.PRINTER_NOT_FOUND,
        )

        expect_error(
            lambda: update_printer(
                data,
                printer_id=other_data.printer_1_id,
                active=False,
            ),
            ErrorCode.PRINTER_NOT_FOUND,
        )

        current = read_printer(
            other_data.printer_1_id
        )

        assert current == original

        # Tampoco debe poder realizar diagnóstico.

        with SessionLocal() as db:

            configure_transaction(db)

            service = PrinterService(db)

            expect_error(
                lambda: service.test_print(
                    data.restaurant_id,
                    other_data.printer_1_id,
                ),
                ErrorCode.PRINTER_NOT_FOUND,
            )

    finally:

        if other_data is not None:

            cleanup_restaurant(other_data)

# -------------------------------------------------------
# 12. Diagnóstico protege configuración
# -------------------------------------------------------

def test_diagnostic_coordination(data):

    original = read_printer(
        data.printer_1_id
    )

    fake_driver = Mock()

    def simulated_transmission(*args, **kwargs):

        # En este punto PrinterService ya construyó
        # el ticket y finalizó la transacción de lectura.

        assert diagnostic_db.in_transaction() is False

        # Intentar cambiar IP desde otra sesión.

        expect_error(
            lambda: update_printer(
                data,
                host=NEW_HOST,
            ),
            ErrorCode.PRINTER_BUSY,
        )

        # Intentar desactivar desde otra sesión.

        expect_error(
            lambda: set_active(
                data,
                active=False,
            ),
            ErrorCode.PRINTER_BUSY,
        )

        # La configuración debe seguir intacta.

        assert (
            read_printer(data.printer_1_id)
            == original
        )

        # Simular transmisión exitosa.

        return 1

    with SessionLocal() as diagnostic_db:

        configure_transaction(
            diagnostic_db
        )

        service = PrinterService(
            diagnostic_db
        )

        with (

            patch(
                "app.domain.printers.printer_service."
                "PrinterFactory"
            ) as factory_mock,

            patch(
                "app.domain.printers.printer_service."
                "print_with_retry",

                side_effect=simulated_transmission,

            ) as print_mock,

        ):

            factory_mock.return_value.create.return_value = (
                fake_driver
            )

            response = service.test_print(
                data.restaurant_id,
                data.printer_1_id,
            )

            assert response.status == "sent"

            assert response.attempts == 1

            print_mock.assert_called_once()

            factory_mock.return_value.create.assert_called_once()

        assert diagnostic_db.in_transaction() is False

    # Después de finalizar el diagnóstico,
    # vuelve a permitirse modificar la configuración.

    printer = update_printer(
        data,
        host=NEW_HOST,
    )

    assert printer["host"] == NEW_HOST

# -------------------------------------------------------
# 13. Una modificación sin confirmar impide la reserva
# -------------------------------------------------------

def test_configuration_transaction(data):

    job_id = prepare_jobs(data)[0]

    with SessionLocal() as admin_db:

        configure_transaction(admin_db)

        stmt = (
            select(Printer)
            .where(
                Printer.id == data.printer_1_id,

                Printer.restaurant_id
                == data.restaurant_id,
            )
            .with_for_update()
        )

        printer = admin_db.execute(
            stmt
        ).scalar_one()

        # Simular desactivación administrativa
        # todavía no confirmada.

        printer.active = False

        admin_db.flush()

        # Desde otra sesión todavía se observa
        # el último valor confirmado.

        assert (
            read_printer(data.printer_1_id)["active"]
            is True
        )

        # Intentar reservar desde otro hilo y sesión.

        with ThreadPoolExecutor(
            max_workers=1
        ) as executor:

            future = executor.submit(
                claim_and_commit,
                WORKER_ID,
            )

            claim = future.result(
                timeout=15
            )

        assert claim is None

        # El trabajo continúa sin reserva.

        job = read_job(job_id)

        assert (
            job["status"]
            == PrintJobStatus.PENDING
        )

        assert job["attempts"] == 0

        # Confirmar modificación administrativa.

        admin_db.commit()

    # Ahora la impresora está inactiva.

    assert (
        read_printer(data.printer_1_id)["active"]
        is False
    )

    # No se reserva, pero debe pasar a BLOCKED.

    assert claim_and_commit(WORKER_ID) is None

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.BLOCKED
    )

    assert job["attempts"] == 0

def main() -> int:

    print("=" * 65)

    print(
        "MARCHA - PRUEBAS DE CONFIGURACIÓN DE IMPRESORAS"
    )

    print("=" * 65)

    ensure_empty_database()

    runner = ConcurrencyTestRunner()

    with TemporaryDirectory() as lock_directory:

        with patch.dict(
            os.environ,
            {
                "PRINTER_LOCK_DIR": lock_directory,
            },
        ):

            runner.run(
                "Cambio técnico sin trabajos pendientes",
                test_technical_change,
            )

            runner.run(
                "Trabajos no resueltos impiden cambios",
                test_unresolved_jobs,
            )

            runner.run(
                "Trabajos resueltos permiten cambios",
                test_resolved_jobs,
            )

            runner.run(
                "Renombrar durante procesamiento",
                test_rename_during_processing,
            )

            runner.run(
                "Detectar cambios efectivos",
                test_no_effective_changes,
            )

            runner.run(
                "Desactivar con trabajos pendientes",
                test_deactivate_with_pending,
            )

            runner.run(
                "Impedir desactivación durante procesamiento",
                test_deactivate_during_processing,
            )

            runner.run(
                "Configuración bloqueada impide cambios",
                test_configuration_busy,
            )

            runner.run(
                "Renombrar con configuración bloqueada",
                test_rename_with_configuration_lock,
            )

            runner.run(
                "Otra impresora continúa disponible",
                test_other_printer_available,
            )

            runner.run(
                "Aislamiento entre restaurantes",
                test_restaurant_isolation,
            )

            runner.run(
                "Coordinación entre diagnóstico y administración",
                test_diagnostic_coordination,
            )

            runner.run(
                "Reserva respeta transacción administrativa",
                test_configuration_transaction,
            )

    ensure_empty_database()

    print()

    print("LIMPIEZA FINAL COMPLETADA")

    runner.summary()

    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())