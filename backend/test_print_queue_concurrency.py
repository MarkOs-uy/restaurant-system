import uuid

from concurrent.futures import ThreadPoolExecutor

from threading import Barrier, Event

from dataclasses import replace

from datetime import timedelta

from collections.abc import Callable

from sqlalchemy import (
    select,
    delete,
    func,
    text,
)

from sqlalchemy.orm import Session

import app.models

from app.db.session import SessionLocal

from app.models.restaurant import Restaurant
from app.models.user import User
from app.models.table import Table
from app.models.order import Order
from app.models.printer import Printer
from app.models.production_station import ProductionStation
from app.models.print_job import PrintJob
from app.models.enums import PrintJobStatus
from app.models.print_job_action import PrintJobAction

from app.domain.errors.base import DomainError
from app.domain.errors.error_codes import ErrorCode

from app.domain.printing.print_queue_service import (
    PrintQueueService,
)

from app.domain.printing.print_job_claim import (
    PrintJobClaim,
)

from test_print_job_model_manual import (
    TestRestaurantData,
    create_test_restaurant,
)

from test_print_queue_service_manual import (
    enqueue_jobs,
)


TEST_DATABASE = "restaurant_test"

WORKER_A = "CONCURRENT_WORKER_A"

WORKER_B = "CONCURRENT_WORKER_B"

TIMEOUT = 15

# -------------------------------------------------------
# Verificar base de datos de pruebas
# -------------------------------------------------------

def ensure_test_database(db: Session) -> None:

    database_name = db.execute(
        text("SELECT current_database()")
    ).scalar_one()

    if database_name != TEST_DATABASE:

        raise RuntimeError(
            "Las pruebas de concurrencia solamente "
            f"pueden ejecutarse sobre {TEST_DATABASE}. "
            f"Base actual: {database_name}"
        )


# -------------------------------------------------------
# Verificar condiciones iniciales
# -------------------------------------------------------

def ensure_empty_database() -> None:

    with SessionLocal() as db:

        ensure_test_database(db)

        restaurants = db.execute(
            select(func.count(Restaurant.id))
        ).scalar_one()

        jobs = db.execute(
            select(func.count(PrintJob.id))
        ).scalar_one()

        action_count = db.execute(
            select(func.count(PrintJobAction.id))
        ).scalar_one()

        assert action_count == 0, (
            "restaurant_test contiene "
            "acciones administrativas de impresión"
        )

        if restaurants != 0 or jobs != 0:

            raise RuntimeError(
                "La base de pruebas debe estar vacía "
                "antes de ejecutar el script. "
                f"Restaurantes: {restaurants}. "
                f"Trabajos: {jobs}."
            )


# -------------------------------------------------------
# Configurar límites de espera de PostgreSQL
# -------------------------------------------------------

def configure_transaction(db: Session) -> None:

    ensure_test_database(db)

    db.execute(
        text("SET LOCAL lock_timeout = '5s'")
    )

    db.execute(
        text("SET LOCAL statement_timeout = '10s'")
    )

# -------------------------------------------------------
# Preparar restaurante temporal
# -------------------------------------------------------

def prepare_restaurant() -> TestRestaurantData:

    with SessionLocal.begin() as db:

        configure_transaction(db)

        data = create_test_restaurant(
            db,
            "CONCURRENCY",
        )

        return data


# -------------------------------------------------------
# Eliminar exclusivamente recursos de prueba
# -------------------------------------------------------

def cleanup_restaurant(
    data: TestRestaurantData,
) -> None:

    with SessionLocal.begin() as db:

        configure_transaction(db)

        restaurant = db.get(
            Restaurant,
            data.restaurant_id,
        )

        if restaurant is None:

            return

        # Protección adicional:
        # comprobar la identidad del restaurante.

        if (
            restaurant.name != data.restaurant_name
            or not restaurant.name.startswith(
                "TEST_PRINT_CONCURRENCY_"
            )
        ):

            raise RuntimeError(
                "Se rechazó la limpieza de un "
                "restaurante no identificado como prueba"
            )

        restaurant_id = data.restaurant_id

        db.execute(
            delete(PrintJobAction)
            .where(
                PrintJobAction.restaurant_id
                == data.restaurant_id
            )
        )

        # Eliminar respetando dependencias.

        db.execute(
            delete(PrintJob).where(
                PrintJob.restaurant_id == restaurant_id
            )
        )

        db.execute(
            delete(Order).where(
                Order.restaurant_id == restaurant_id
            )
        )

        db.execute(
            delete(ProductionStation).where(
                ProductionStation.restaurant_id
                == restaurant_id
            )
        )

        db.execute(
            delete(Printer).where(
                Printer.restaurant_id == restaurant_id
            )
        )

        db.execute(
            delete(Table).where(
                Table.restaurant_id == restaurant_id
            )
        )

        db.execute(
            delete(User).where(
                User.restaurant_id == restaurant_id
            )
        )

        db.execute(
            delete(Restaurant).where(
                Restaurant.id == restaurant_id
            )
        )

    # -------------------------------------------------------
# Crear trabajos y confirmar la transacción
# -------------------------------------------------------

def prepare_jobs(
    data: TestRestaurantData,
    quantity: int = 1,
    printer_number: int = 1,
) -> list[int]:

    with SessionLocal.begin() as db:

        configure_transaction(db)

        jobs = enqueue_jobs(
            db,
            data,
            quantity=quantity,
            printer_number=printer_number,
        )

        db.flush()

        return [
            job.id
            for job in jobs
        ]


# -------------------------------------------------------
# Reservar trabajo y confirmar
# -------------------------------------------------------

def claim_and_commit(
    worker_id: str,
    barrier: Barrier | None = None,
) -> PrintJobClaim | None:

    with SessionLocal.begin() as db:

        configure_transaction(db)

        if barrier is not None:

            barrier.wait(timeout=TIMEOUT)

        queue = PrintQueueService(db)

        claim = queue.claim_next(
            worker_id=worker_id
        )

        return claim


# -------------------------------------------------------
# Finalizar trabajo
# -------------------------------------------------------

def finish_claim(
    claim: PrintJobClaim,
) -> None:

    with SessionLocal.begin() as db:

        configure_transaction(db)

        queue = PrintQueueService(db)

        queue.mark_sent(claim)


# -------------------------------------------------------
# Recuperar estado persistido de un trabajo
# -------------------------------------------------------

def read_job(job_id: int) -> dict:

    with SessionLocal() as db:

        ensure_test_database(db)

        job = db.get(
            PrintJob,
            job_id,
        )

        assert job is not None, (
            f"No existe el trabajo {job_id}"
        )

        return {
            "id": job.id,
            "status": job.status,
            "attempts": job.attempts,
            "worker_id": job.worker_id,
            "claim_token": job.claim_token,
            "printer_id": job.printer_id,
            "sent_at": job.sent_at,
            "started_at": job.started_at,
        }


# -------------------------------------------------------
# Ejecutar dos reservas concurrentes
# -------------------------------------------------------

def concurrent_claims() -> list[PrintJobClaim]:

    barrier = Barrier(2)

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        future_a = executor.submit(
            claim_and_commit,
            WORKER_A,
            barrier,
        )

        future_b = executor.submit(
            claim_and_commit,
            WORKER_B,
            barrier,
        )

        results = [
            future_a.result(timeout=TIMEOUT),
            future_b.result(timeout=TIMEOUT),
        ]

    return [
        claim
        for claim in results
        if claim is not None
    ]

# -------------------------------------------------------
# Ejecutor de pruebas concurrentes
# -------------------------------------------------------

class ConcurrencyTestRunner:

    def __init__(self) -> None:

        self.passed = 0

        self.failed = 0

    def run(
        self,
        name: str,
        action: Callable[[TestRestaurantData], None],
    ) -> None:

        data = None

        error = None

        cleanup_error = None

        try:

            ensure_empty_database()

            data = prepare_restaurant()

            action(data)

        except Exception as exc:

            error = (
                f"{type(exc).__name__}: {exc}"
            )

        finally:

            if data is not None:

                try:

                    cleanup_restaurant(data)

                    ensure_empty_database()

                except Exception as exc:

                    cleanup_error = (
                        f"{type(exc).__name__}: {exc}"
                    )

        if error is None and cleanup_error is None:

            self.passed += 1

            print(f"[OK] {name}")

        else:

            self.failed += 1

            print(f"[ERROR] {name}")

            if error is not None:

                print(f"        {error}")

            if cleanup_error is not None:

                print(
                    "        ERROR DE LIMPIEZA:",
                    cleanup_error,
                )

                raise RuntimeError(
                    "No se continuará ejecutando pruebas "
                    "porque falló la limpieza."
                )

    def summary(self) -> None:

        total = self.passed + self.failed

        print()

        print("=" * 65)

        print("RESULTADO DE LAS PRUEBAS DE CONCURRENCIA")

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
# 1. Dos trabajadores compiten por un único trabajo
# -------------------------------------------------------

def test_single_job(
    data: TestRestaurantData,
) -> None:

    job_id = prepare_jobs(
        data,
        quantity=1,
    )[0]

    claims = concurrent_claims()

    assert len(claims) == 1, (
        f"Se esperaba una reserva, "
        f"se obtuvieron {len(claims)}"
    )

    claim = claims[0]

    assert claim.job_id == job_id

    assert claim.attempt == 1

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.PROCESSING
    )

    assert job["attempts"] == 1

    assert (
        job["worker_id"]
        == claim.worker_id
    )

    assert (
        job["claim_token"]
        == claim.claim_token
    )

    print(
        f"        Reserva obtenida por "
        f"{claim.worker_id}"
    )

# -------------------------------------------------------
# 2. Dos trabajos para la misma impresora
# -------------------------------------------------------

def test_same_printer(
    data: TestRestaurantData,
) -> None:

    job_ids = prepare_jobs(
        data,
        quantity=2,
        printer_number=1,
    )

    claims = concurrent_claims()

    assert len(claims) == 1, (
        f"Se esperaba una única reserva, "
        f"se obtuvieron {len(claims)}"
    )

    first_job = read_job(job_ids[0])

    second_job = read_job(job_ids[1])

    assert claims[0].job_id == job_ids[0], (
        "No se respetó el orden FIFO"
    )

    assert (
        first_job["status"]
        == PrintJobStatus.PROCESSING
    )

    assert (
        second_job["status"]
        == PrintJobStatus.PENDING
    )

    assert first_job["attempts"] == 1

    assert second_job["attempts"] == 0

# -------------------------------------------------------
# 3. Procesamiento independiente por impresora
# -------------------------------------------------------

def test_different_printers(
    data: TestRestaurantData,
) -> None:

    first_id = prepare_jobs(
        data,
        printer_number=1,
    )[0]

    second_id = prepare_jobs(
        data,
        printer_number=2,
    )[0]

    claims = concurrent_claims()

    assert len(claims) == 2, (
        f"Se esperaban dos reservas, "
        f"se obtuvieron {len(claims)}"
    )

    claimed_ids = {
        claim.job_id
        for claim in claims
    }

    assert claimed_ids == {
        first_id,
        second_id,
    }

    claimed_printers = {
        claim.printer_id
        for claim in claims
    }

    assert len(claimed_printers) == 2

    for job_id in (first_id, second_id):

        job = read_job(job_id)

        assert (
            job["status"]
            == PrintJobStatus.PROCESSING
        )

        assert job["attempts"] == 1

# -------------------------------------------------------
# 4. SKIP LOCKED permite atender otra impresora
# -------------------------------------------------------

def test_skip_locked(
    data: TestRestaurantData,
) -> None:

    first_id = prepare_jobs(
        data,
        printer_number=1,
    )[0]

    second_id = prepare_jobs(
        data,
        printer_number=2,
    )[0]

    printer_locked = Event()

    release_printer = Event()

    # ---------------------------------------------------
    # Trabajador que mantiene bloqueada la impresora 1
    # ---------------------------------------------------

    def lock_first_printer():

        with SessionLocal.begin() as db:

            configure_transaction(db)

            stmt = (
                select(Printer)
                .where(
                    Printer.id == data.printer_1_id
                )
                .with_for_update()
            )

            printer = db.execute(
                stmt
            ).scalar_one()

            assert printer.id == data.printer_1_id

            printer_locked.set()

            if not release_printer.wait(
                timeout=TIMEOUT
            ):

                raise TimeoutError(
                    "No se recibió señal para "
                    "liberar la impresora"
                )

    # ---------------------------------------------------
    # Ejecutar ambos trabajadores
    # ---------------------------------------------------

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        lock_future = executor.submit(
            lock_first_printer
        )

        try:

            assert printer_locked.wait(
                timeout=TIMEOUT
            ), (
                "No se obtuvo el bloqueo inicial"
            )

            claim_future = executor.submit(
                claim_and_commit,
                WORKER_B,
            )

            claim = claim_future.result(
                timeout=TIMEOUT
            )

            assert claim is not None, (
                "No se obtuvo una reserva "
                "para la segunda impresora"
            )

            assert claim.job_id == second_id

            assert (
                claim.printer_id
                == data.printer_2_id
            )

            first_job = read_job(first_id)

            assert (
                first_job["status"]
                == PrintJobStatus.PENDING
            )

        finally:

            release_printer.set()

            lock_future.result(
                timeout=TIMEOUT
            )

    # ---------------------------------------------------
    # Después de liberar la impresora 1,
    # su trabajo vuelve a estar disponible.
    # ---------------------------------------------------

    next_claim = claim_and_commit(
        WORKER_A
    )

    assert next_claim is not None

    assert next_claim.job_id == first_id

# -------------------------------------------------------
# 5. Rollback de una reserva
# -------------------------------------------------------

def test_claim_rollback(
    data: TestRestaurantData,
) -> None:

    job_id = prepare_jobs(data)[0]

    claim = None

    # ---------------------------------------------------
    # Reservar sin confirmar
    # ---------------------------------------------------

    with SessionLocal() as db:

        configure_transaction(db)

        queue = PrintQueueService(db)

        claim = queue.claim_next(
            WORKER_A
        )

        assert claim is not None

        assert claim.job_id == job_id

        assert claim.attempt == 1

        # -----------------------------------------------
        # Otra sesión debe observar el estado anterior.
        # -----------------------------------------------

        persisted = read_job(job_id)

        assert (
            persisted["status"]
            == PrintJobStatus.PENDING
        )

        assert persisted["attempts"] == 0

        # -----------------------------------------------
        # Otro trabajador no puede obtener la reserva
        # mientras conservamos el bloqueo.
        # -----------------------------------------------

        with ThreadPoolExecutor(
            max_workers=1
        ) as executor:

            future = executor.submit(
                claim_and_commit,
                WORKER_B,
            )

            other_claim = future.result(
                timeout=TIMEOUT
            )

        assert other_claim is None

        # -----------------------------------------------
        # Revertir la reserva
        # -----------------------------------------------

        db.rollback()

    # ---------------------------------------------------
    # Verificar estado persistido
    # ---------------------------------------------------

    job = read_job(job_id)

    assert job["status"] == PrintJobStatus.PENDING

    assert job["attempts"] == 0

    assert job["worker_id"] is None

    assert job["claim_token"] is None

    assert job["started_at"] is None

    # ---------------------------------------------------
    # El segundo trabajador ahora puede reservar
    # ---------------------------------------------------

    new_claim = claim_and_commit(
        WORKER_B
    )

    assert new_claim is not None

    assert new_claim.job_id == job_id

    assert new_claim.attempt == 1

    assert (
        new_claim.claim_token
        != claim.claim_token
    )

# -------------------------------------------------------
# 6. Reserva confirmada y liberación de cola
# -------------------------------------------------------

def test_committed_claim(
    data: TestRestaurantData,
) -> None:

    job_ids = prepare_jobs(
        data,
        quantity=2,
    )

    first_claim = claim_and_commit(
        WORKER_A
    )

    assert first_claim is not None

    assert first_claim.job_id == job_ids[0]

    # ---------------------------------------------------
    # La primera sesión ya está cerrada.
    # No conserva bloqueos de fila.
    # ---------------------------------------------------

    persisted = read_job(job_ids[0])

    assert (
        persisted["status"]
        == PrintJobStatus.PROCESSING
    )

    assert (
        persisted["claim_token"]
        == first_claim.claim_token
    )

    # ---------------------------------------------------
    # Otro trabajador intenta reservar.
    # ---------------------------------------------------

    second_claim = claim_and_commit(
        WORKER_B
    )

    assert second_claim is None, (
        "Se reservó un trabajo mientras existía "
        "una reserva activa para la impresora"
    )

    # ---------------------------------------------------
    # Finalizar primer trabajo.
    # ---------------------------------------------------

    finish_claim(first_claim)

    persisted = read_job(job_ids[0])

    assert (
        persisted["status"]
        == PrintJobStatus.SENT
    )

    assert persisted["sent_at"] is not None

    assert persisted["worker_id"] is None

    assert persisted["claim_token"] is None

    # ---------------------------------------------------
    # Ahora el segundo trabajo queda disponible.
    # ---------------------------------------------------

    next_claim = claim_and_commit(
        WORKER_B
    )

    assert next_claim is not None

    assert next_claim.job_id == job_ids[1]

    assert next_claim.attempt == 1

# -------------------------------------------------------
# 7. Protección frente a tokens antiguos
# -------------------------------------------------------

def test_stale_claim(
    data: TestRestaurantData,
) -> None:

    job_id = prepare_jobs(data)[0]

    first_claim = claim_and_commit(
        WORKER_A
    )

    assert first_claim is not None

    assert first_claim.attempt == 1

    # ---------------------------------------------------
    # Simular fallo seguro de conexión.
    # ---------------------------------------------------

    with SessionLocal.begin() as db:

        configure_transaction(db)

        queue = PrintQueueService(db)

        status = queue.schedule_retry(
            first_claim,
            ErrorCode.PRINTER_CONNECTION_FAILED.value,
            "Simulated connection timeout",
        )

        assert status == PrintJobStatus.RETRY_WAIT

        # Adelantar vencimiento del reintento
        # sin necesidad de utilizar sleep().

        job = db.get(
            PrintJob,
            job_id,
        )

        now = db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

        job.next_attempt_at = (
            now - timedelta(seconds=1)
        )

        db.flush()

    # ---------------------------------------------------
    # Otro trabajador obtiene una nueva reserva.
    # ---------------------------------------------------

    second_claim = claim_and_commit(
        WORKER_B
    )

    assert second_claim is not None

    assert second_claim.job_id == job_id

    assert second_claim.attempt == 2

    assert (
        second_claim.claim_token
        != first_claim.claim_token
    )

    # ---------------------------------------------------
    # La reserva anterior intenta finalizar el trabajo.
    # ---------------------------------------------------

    try:

        finish_claim(first_claim)

    except DomainError as exc:

        assert (
            exc.code
            == ErrorCode.PRINT_JOB_CLAIM_LOST
        ), (
            f"Código inesperado: {exc.code}"
        )

    else:

        raise AssertionError(
            "Una reserva obsoleta pudo "
            "finalizar el trabajo"
        )

    # ---------------------------------------------------
    # Verificar que no se modificó la reserva actual.
    # ---------------------------------------------------

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.PROCESSING
    )

    assert job["attempts"] == 2

    assert job["worker_id"] == WORKER_B

    assert (
        job["claim_token"]
        == second_claim.claim_token
    )

    # ---------------------------------------------------
    # La reserva vigente sí debe poder finalizar.
    # ---------------------------------------------------

    finish_claim(second_claim)

    final_job = read_job(job_id)

    assert (
        final_job["status"]
        == PrintJobStatus.SENT
    )

# -------------------------------------------------------
# Programa principal
# -------------------------------------------------------

def main() -> int:

    print("=" * 65)

    print("MARCHA - PRUEBAS DE CONCURRENCIA")

    print("=" * 65)

    ensure_empty_database()

    print()

    print(
        f"Base de datos verificada: {TEST_DATABASE}"
    )

    print()

    runner = ConcurrencyTestRunner()

    runner.run(
        "Dos trabajadores y un único trabajo",
        test_single_job,
    )

    runner.run(
        "Exclusividad y FIFO por impresora",
        test_same_printer,
    )

    runner.run(
        "Reservas en impresoras diferentes",
        test_different_printers,
    )

    runner.run(
        "SKIP LOCKED permite atender otra impresora",
        test_skip_locked,
    )

    runner.run(
        "Rollback libera reserva no confirmada",
        test_claim_rollback,
    )

    runner.run(
        "Commit protege reserva y SENT libera cola",
        test_committed_claim,
    )

    runner.run(
        "Rechazar reserva antigua después de reintento",
        test_stale_claim,
    )

    # ---------------------------------------------------
    # Comprobación final
    # ---------------------------------------------------

    ensure_empty_database()

    print()

    print(
        "LIMPIEZA FINAL: base de pruebas vacía "
        "de restaurantes y trabajos de impresión"
    )

    runner.summary()

    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())