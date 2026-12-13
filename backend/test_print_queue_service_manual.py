import uuid

from dataclasses import replace

from datetime import timedelta

from sqlalchemy import select, func

from sqlalchemy.orm import Session

import app.models

from app.db.session import SessionLocal

from app.models.enums import PrintJobStatus

from app.models.print_job import PrintJob

from app.models.printer import Printer

from app.models.production_station import (
    ProductionStation,
)

from app.domain.errors.error_codes import ErrorCode

from app.domain.printing.print_job_service import (
    PrintJobService,
)

from app.domain.printing.print_queue_service import (
    PrintQueueService,
)

from test_print_job_model_manual import (
    TestRunner,
    TestRestaurantData,
    create_test_restaurant,
)

from test_print_job_service_manual import (
    build_ticket,
    configure_station,
)


WORKER_A = "TEST_WORKER_A"

WORKER_B = "TEST_WORKER_B"


# -------------------------------------------------------
# Obtener hora desde PostgreSQL
# -------------------------------------------------------

def database_now(db: Session):

    return db.execute(
        select(func.clock_timestamp())
    ).scalar_one()


# -------------------------------------------------------
# Generar trabajos de prueba
# -------------------------------------------------------

def enqueue_jobs(
    db: Session,
    data: TestRestaurantData,
    quantity: int = 1,
    printer_number: int = 1,
) -> list[PrintJob]:

    station = db.get(
        ProductionStation,
        data.kitchen_id,
    )

    printer_id = (
        data.printer_1_id
        if printer_number == 1
        else data.printer_2_id
    )

    printer = db.get(
        Printer,
        printer_id,
    )

    printer.active = True

    station.printer_id = printer_id

    station.printer_enabled = True

    db.flush()

    service = PrintJobService(db)

    jobs = []

    for _ in range(quantity):

        job = service.enqueue(
            data.restaurant_id,
            uuid.uuid4(),
            build_ticket(data),
        )

        assert job is not None

        jobs.append(job)

    return jobs

def test_claims(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- RESERVA DE TRABAJOS ---")

    queue = PrintQueueService(db)

    # 1. Cola vacía.

    def empty_queue():

        assert queue.claim_next(WORKER_A) is None

    runner.expect_success(
        "Cola vacía devuelve None",
        empty_queue,
    )

    # 2. Reserva válida.

    def valid_claim():

        job = enqueue_jobs(db, data)[0]

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        assert claim.job_id == job.id

        assert claim.worker_id == WORKER_A

        assert claim.attempt == 1

        assert claim.max_attempts == 6

        assert claim.claim_token is not None

        assert job.status == PrintJobStatus.PROCESSING

        assert job.attempts == 1

        assert job.started_at is not None

        assert job.worker_id == WORKER_A

        assert job.claim_token == claim.claim_token

    runner.expect_success(
        "Reservar trabajo PENDING",
        valid_claim,
    )

    # 3. Impedir segunda reserva.

    def duplicate_claim():

        enqueue_jobs(db, data)

        first = queue.claim_next(WORKER_A)

        second = queue.claim_next(WORKER_B)

        assert first is not None

        assert second is None

    runner.expect_success(
        "Impedir reserva duplicada",
        duplicate_claim,
    )

    # 4. Orden FIFO.

    def fifo_order():

        jobs = enqueue_jobs(
            db,
            data,
            quantity=3,
        )

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        assert claim.job_id == jobs[0].id

    runner.expect_success(
        "Reservar primer trabajo de la cola",
        fifo_order,
    )

    # 5. Exclusividad por impresora.

    def printer_exclusivity():

        enqueue_jobs(
            db,
            data,
            quantity=3,
        )

        first = queue.claim_next(WORKER_A)

        assert first is not None

        second = queue.claim_next(WORKER_B)

        assert second is None

    runner.expect_success(
        "Una reserva activa por impresora",
        printer_exclusivity,
    )

    # 6. Independencia entre impresoras.

    def independent_printers():

        first_job = enqueue_jobs(
            db,
            data,
            printer_number=1,
        )[0]

        second_job = enqueue_jobs(
            db,
            data,
            printer_number=2,
        )[0]

        first_claim = queue.claim_next(WORKER_A)

        second_claim = queue.claim_next(WORKER_B)

        assert first_claim is not None

        assert second_claim is not None

        assert first_claim.job_id == first_job.id

        assert second_claim.job_id == second_job.id

        assert (
            first_claim.printer_id
            != second_claim.printer_id
        )

    runner.expect_success(
        "Reservar trabajos de impresoras diferentes",
        independent_printers,
    )

def test_completion(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- FINALIZACIÓN Y PROPIEDAD ---")

    queue = PrintQueueService(db)

    # 7. Finalización exitosa.

    def successful_completion():

        job = enqueue_jobs(db, data)[0]

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        queue.mark_sent(claim)

        assert job.status == PrintJobStatus.SENT

        assert job.sent_at is not None

        assert job.finished_at is not None

        assert job.worker_id is None

        assert job.claim_token is None

    runner.expect_success(
        "Finalizar trabajo como SENT",
        successful_completion,
    )

    # 8. Liberar impresora.

    def release_printer():

        jobs = enqueue_jobs(
            db,
            data,
            quantity=2,
        )

        first = queue.claim_next(WORKER_A)

        assert first is not None

        queue.mark_sent(first)

        second = queue.claim_next(WORKER_B)

        assert second is not None

        assert second.job_id == jobs[1].id

    runner.expect_success(
        "SENT libera siguiente trabajo",
        release_printer,
    )

    # 9. Token incorrecto.

    def invalid_token():

        enqueue_jobs(db, data)

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        invalid_claim = replace(
            claim,
            claim_token=uuid.uuid4(),
        )

        queue.mark_sent(invalid_claim)

    runner.expect_domain_error(
        "Rechazar claim_token incorrecto",
        ErrorCode.PRINT_JOB_CLAIM_LOST,
        invalid_token,
    )

    # 10. Trabajador incorrecto.

    def invalid_worker():

        enqueue_jobs(db, data)

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        invalid_claim = replace(
            claim,
            worker_id=WORKER_B,
        )

        queue.mark_sent(invalid_claim)

    runner.expect_domain_error(
        "Rechazar trabajador incorrecto",
        ErrorCode.PRINT_JOB_CLAIM_LOST,
        invalid_worker,
    )

    # 11. Reutilizar reserva finalizada.

    def stale_claim():

        enqueue_jobs(db, data)

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        queue.mark_sent(claim)

        queue.mark_sent(claim)

    runner.expect_domain_error(
        "Rechazar reserva ya finalizada",
        ErrorCode.PRINT_JOB_CLAIM_LOST,
        stale_claim,
    )

def test_retries(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- REINTENTOS PERSISTENTES ---")

    queue = PrintQueueService(db)

    # 12. Programar reintento.

    def schedule_retry():

        job = enqueue_jobs(db, data)[0]

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        before = database_now(db)

        status = queue.schedule_retry(
            claim,
            ErrorCode.PRINTER_CONNECTION_FAILED.value,
            "Simulated connection timeout",
        )

        after = database_now(db)

        assert status == PrintJobStatus.RETRY_WAIT

        assert job.status == PrintJobStatus.RETRY_WAIT

        assert job.attempts == 1

        assert job.worker_id is None

        assert job.claim_token is None

        assert (
            before + timedelta(seconds=1)
            <= job.next_attempt_at
            <= after + timedelta(seconds=1)
        )

    runner.expect_success(
        "Programar reintento persistente",
        schedule_retry,
    )

    # 13. Reintento todavía no disponible.

    def retry_not_ready():

        job = enqueue_jobs(db, data)[0]

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        queue.schedule_retry(
            claim,
            "connection_failed",
            "Simulated timeout",
        )

        job.next_attempt_at = (
            database_now(db)
            + timedelta(hours=1)
        )

        db.flush()

        assert queue.claim_next(WORKER_B) is None

    runner.expect_success(
        "Respetar next_attempt_at",
        retry_not_ready,
    )

    # 14. Reintento disponible.

    def retry_ready():

        job = enqueue_jobs(db, data)[0]

        first = queue.claim_next(WORKER_A)

        assert first is not None

        queue.schedule_retry(
            first,
            "connection_failed",
            "Simulated timeout",
        )

        job.next_attempt_at = (
            database_now(db)
            - timedelta(seconds=1)
        )

        db.flush()

        second = queue.claim_next(WORKER_B)

        assert second is not None

        assert second.job_id == first.job_id

        assert second.attempt == 2

        assert second.claim_token != first.claim_token

    runner.expect_success(
        "Reservar reintento con nuevo token",
        retry_ready,
    )

    # 15. Un reintento bloquea trabajos posteriores.

    def retry_preserves_order():

        jobs = enqueue_jobs(
            db,
            data,
            quantity=2,
        )

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        queue.schedule_retry(
            claim,
            "connection_failed",
            "Simulated timeout",
        )

        jobs[0].next_attempt_at = (
            database_now(db)
            + timedelta(hours=1)
        )

        db.flush()

        assert queue.claim_next(WORKER_B) is None

        assert jobs[1].status == PrintJobStatus.PENDING

    runner.expect_success(
        "RETRY_WAIT conserva orden FIFO",
        retry_preserves_order,
    )

    # 16. Otras impresoras siguen disponibles.

    def retry_does_not_block_other_printers():

        first_job = enqueue_jobs(
            db,
            data,
            printer_number=1,
        )[0]

        second_job = enqueue_jobs(
            db,
            data,
            printer_number=2,
        )[0]

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        queue.schedule_retry(
            claim,
            "connection_failed",
            "Simulated timeout",
        )

        first_job.next_attempt_at = (
            database_now(db)
            + timedelta(hours=1)
        )

        db.flush()

        other_claim = queue.claim_next(WORKER_B)

        assert other_claim is not None

        assert other_claim.job_id == second_job.id

    runner.expect_success(
        "RETRY_WAIT no bloquea otras impresoras",
        retry_does_not_block_other_printers,
    )

    # 17. Agotamiento de intentos.

    def exhausted_attempts():

        job = enqueue_jobs(db, data)[0]

        job.attempts = 5

        db.flush()

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        assert claim.attempt == 6

        status = queue.schedule_retry(
            claim,
            "connection_failed",
            "Simulated timeout",
        )

        assert status == PrintJobStatus.FAILED

        assert job.attempts == 6

        assert job.finished_at is not None

        assert job.worker_id is None

        assert job.claim_token is None

    runner.expect_success(
        "Agotar máximo de intentos",
        exhausted_attempts,
    )

def test_problematic_states(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- ESTADOS PROBLEMÁTICOS ---")

    queue = PrintQueueService(db)

    # 18. Fallo definitivo.

    def failed_job():

        jobs = enqueue_jobs(
            db,
            data,
            quantity=2,
        )

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        queue.mark_failed(
            claim,
            "configuration_error",
            "Invalid printer configuration",
        )

        assert jobs[0].status == PrintJobStatus.FAILED

        assert jobs[0].finished_at is not None

        assert queue.claim_next(WORKER_B) is None

    runner.expect_success(
        "FAILED bloquea trabajos posteriores",
        failed_job,
    )

    # 19. Envío incierto.

    def uncertain_job():

        jobs = enqueue_jobs(
            db,
            data,
            quantity=2,
        )

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        queue.mark_uncertain(
            claim,
            "send_error",
            "Delivery could not be confirmed",
        )

        assert (
            jobs[0].status
            == PrintJobStatus.UNCERTAIN
        )

        assert jobs[0].worker_id is None

        assert jobs[0].claim_token is None

        assert queue.claim_next(WORKER_B) is None

    runner.expect_success(
        "UNCERTAIN no se reintenta automáticamente",
        uncertain_job,
    )

    # 20. Bloqueo administrativo.

    def blocked_job():

        jobs = enqueue_jobs(
            db,
            data,
            quantity=2,
        )

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        queue.mark_blocked(
            claim,
            ErrorCode.PRINTER_INACTIVE.value,
            "Printer was deactivated",
        )

        assert jobs[0].status == PrintJobStatus.BLOCKED

        assert queue.claim_next(WORKER_B) is None

    runner.expect_success(
        "BLOCKED conserva el orden de la cola",
        blocked_job,
    )

    # 21. Impresora desactivada antes de reservar.

    def inactive_printer():

        job = enqueue_jobs(db, data)[0]

        printer = db.get(
            Printer,
            job.printer_id,
        )

        printer.active = False

        db.flush()

        claim = queue.claim_next(WORKER_A)

        assert claim is None

        assert job.status == PrintJobStatus.BLOCKED

        assert job.attempts == 0

        assert (
            job.last_error_code
            == ErrorCode.PRINTER_INACTIVE.value
        )

    runner.expect_success(
        "Impresora inactiva bloquea sin consumir intento",
        inactive_printer,
    )

    # 22. Payload incompatible.

    def invalid_payload():

        job = enqueue_jobs(db, data)[0]

        job.payload = {
            **job.payload,
            "schema_version": 999,
        }

        db.flush()

        claim = queue.claim_next(WORKER_A)

        assert claim is None

        assert job.status == PrintJobStatus.FAILED

        assert job.attempts == 0

        assert (
            job.last_error_code
            == ErrorCode.PRINT_JOB_INVALID_PAYLOAD.value
        )

    runner.expect_success(
        "Payload incompatible produce FAILED",
        invalid_payload,
    )

    # 23. Trabajo descartado no bloquea la cola.

    def discarded_job():

        jobs = enqueue_jobs(
            db,
            data,
            quantity=2,
        )

        jobs[0].status = PrintJobStatus.DISCARDED

        jobs[0].finished_at = database_now(db)

        db.flush()

        claim = queue.claim_next(WORKER_A)

        assert claim is not None

        assert claim.job_id == jobs[1].id

    runner.expect_success(
        "DISCARDED permite continuar la cola",
        discarded_job,
    )

def test_stale_reservation(
    runner: TestRunner,
    db: Session,
    data: TestRestaurantData,
) -> None:

    print()
    print("--- RESERVAS OBSOLETAS ---")

    queue = PrintQueueService(db)

    # 24. Rechazar resultado de intento anterior.

    def old_reservation():

        job = enqueue_jobs(db, data)[0]

        first = queue.claim_next(WORKER_A)

        assert first is not None

        queue.schedule_retry(
            first,
            "connection_failed",
            "Simulated timeout",
        )

        job.next_attempt_at = (
            database_now(db)
            - timedelta(seconds=1)
        )

        db.flush()

        second = queue.claim_next(WORKER_B)

        assert second is not None

        assert second.claim_token != first.claim_token

        queue.mark_sent(first)

    runner.expect_domain_error(
        "Reserva anterior no puede finalizar nuevo intento",
        ErrorCode.PRINT_JOB_CLAIM_LOST,
        old_reservation,
    )

def main() -> int:

    print("=" * 65)

    print("MARCHA - PRUEBAS DE PRINT QUEUE SERVICE")

    print("=" * 65)

    with SessionLocal() as db:

        runner = TestRunner(db)

        try:

            # La cola es global, no está limitada
            # al restaurante ficticio.

            existing_jobs = db.execute(
                select(func.count(PrintJob.id))
            ).scalar_one()

            if existing_jobs != 0:

                raise RuntimeError(
                    "Estas pruebas requieren una tabla "
                    "print_jobs vacía en desarrollo"
                )

            data = create_test_restaurant(
                db,
                "QUEUE",
            )

            print()

            print("Datos temporales creados correctamente")

            test_claims(
                runner,
                db,
                data,
            )

            test_completion(
                runner,
                db,
                data,
            )

            test_retries(
                runner,
                db,
                data,
            )

            test_problematic_states(
                runner,
                db,
                data,
            )

            test_stale_reservation(
                runner,
                db,
                data,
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

