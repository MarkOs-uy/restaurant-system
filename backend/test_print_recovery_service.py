import uuid

from dataclasses import replace

from sqlalchemy import select

from app.db.session import SessionLocal

from app.models.print_job import PrintJob

from app.models.enums import PrintJobStatus

from app.domain.errors.base import DomainError

from app.domain.errors.error_codes import ErrorCode

from app.domain.printing.print_recovery_service import (
    PrintRecoveryService,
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


WORKER_A = "RECOVERY_TEST_WORKER_A"

WORKER_B = "RECOVERY_TEST_WORKER_B"


# -------------------------------------------------------
# Listar reservas existentes
# -------------------------------------------------------

def get_reservations(
    restaurant_id: int | None = None,
):

    with SessionLocal() as db:

        configure_transaction(db)

        service = PrintRecoveryService(db)

        return service.list_processing(
            restaurant_id=restaurant_id
        )


# -------------------------------------------------------
# Preparar una reserva confirmada
# -------------------------------------------------------

def prepare_reservation(
    data: TestRestaurantData,
):

    job_id = prepare_jobs(data)[0]

    claim = claim_and_commit(WORKER_A)

    assert claim is not None

    assert claim.job_id == job_id

    reservations = get_reservations(
        data.restaurant_id
    )

    assert len(reservations) == 1

    return reservations[0]


# -------------------------------------------------------
# Recuperar una reserva y confirmar
# -------------------------------------------------------

def recover_and_commit(reservation):

    with SessionLocal.begin() as db:

        configure_transaction(db)

        service = PrintRecoveryService(db)

        service.recover_abandoned(
            reservation
        )


# -------------------------------------------------------
# Comprobar rechazo de recuperación
# -------------------------------------------------------

def expect_recovery_conflict(reservation):

    try:

        recover_and_commit(reservation)

    except DomainError as exc:

        assert (
            exc.code
            == ErrorCode.PRINT_JOB_RECOVERY_CONFLICT
        ), (
            f"Código inesperado: {exc.code}"
        )

    else:

        raise AssertionError(
            "La recuperación debería haber "
            "sido rechazada"
        )

# -------------------------------------------------------
# 1. Cola vacía
# -------------------------------------------------------

def test_empty_queue(
    data: TestRestaurantData,
):

    assert get_reservations() == []


# -------------------------------------------------------
# 2. Listar solamente PROCESSING
# -------------------------------------------------------

def test_list_processing(
    data: TestRestaurantData,
):

    job_ids = prepare_jobs(
        data,
        quantity=3,
    )

    claim = claim_and_commit(WORKER_A)

    assert claim is not None

    reservations = get_reservations(
        data.restaurant_id
    )

    assert len(reservations) == 1

    reservation = reservations[0]

    assert reservation.job_id == job_ids[0]

    assert reservation.worker_id == WORKER_A

    assert (
        reservation.claim_token
        == claim.claim_token
    )

    assert reservation.attempts == 1

    assert reservation.started_at is not None


# -------------------------------------------------------
# 3. Recuperar reserva abandonada
# -------------------------------------------------------

def test_recover_abandoned(
    data: TestRestaurantData,
):

    reservation = prepare_reservation(data)

    with SessionLocal() as db:

        configure_transaction(db)

        job = db.get(
            PrintJob,
            reservation.job_id,
        )

        original_payload = job.payload

        original_operation_id = job.operation_id

        original_next_attempt_at = (
            job.next_attempt_at
        )

    recover_and_commit(reservation)

    with SessionLocal() as db:

        configure_transaction(db)

        job = db.get(
            PrintJob,
            reservation.job_id,
        )

        assert (
            job.status
            == PrintJobStatus.UNCERTAIN
        )

        assert job.worker_id is None

        assert job.claim_token is None

        assert job.sent_at is None

        assert job.finished_at is not None

        assert (
            job.attempts
            == reservation.attempts
        )

        assert (
            job.started_at
            == reservation.started_at
        )

        assert (
            job.last_error_code
            == ErrorCode.PRINT_JOB_ABANDONED.value
        )

        assert (
            reservation.worker_id
            in job.last_error
        )

        assert (
            str(reservation.claim_token)
            in job.last_error
        )

        assert job.payload == original_payload

        assert (
            job.operation_id
            == original_operation_id
        )

        assert (
            job.next_attempt_at
            == original_next_attempt_at
        )

    assert get_reservations() == []

# -------------------------------------------------------
# 4. Token incorrecto
# -------------------------------------------------------

def test_invalid_token(
    data: TestRestaurantData,
):

    reservation = prepare_reservation(data)

    invalid_reservation = replace(
        reservation,
        claim_token=uuid.uuid4(),
    )

    expect_recovery_conflict(
        invalid_reservation
    )

    job = read_job(
        reservation.job_id
    )

    assert (
        job["status"]
        == PrintJobStatus.PROCESSING
    )

    assert (
        job["claim_token"]
        == reservation.claim_token
    )


# -------------------------------------------------------
# 5. Trabajo finalizado después de la inspección
# -------------------------------------------------------

def test_finished_job(
    data: TestRestaurantData,
):

    job_id = prepare_jobs(data)[0]

    claim = claim_and_commit(WORKER_A)

    assert claim is not None

    reservation = get_reservations()[0]

    # El trabajador original finaliza normalmente.

    finish_claim(claim)

    # Intentar recuperar la antigua instantánea.

    expect_recovery_conflict(
        reservation
    )

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.SENT
    )

    assert job["sent_at"] is not None


# -------------------------------------------------------
# 6. Impedir doble recuperación
# -------------------------------------------------------

def test_duplicate_recovery(
    data: TestRestaurantData,
):

    reservation = prepare_reservation(data)

    recover_and_commit(reservation)

    expect_recovery_conflict(
        reservation
    )

    job = read_job(
        reservation.job_id
    )

    assert (
        job["status"]
        == PrintJobStatus.UNCERTAIN
    )

    assert job["attempts"] == 1

# -------------------------------------------------------
# 7. Aislamiento multi-tenant
# -------------------------------------------------------

def test_restaurant_isolation(
    data: TestRestaurantData,
):

    other_data = None

    try:

        # Crear un segundo restaurante temporal.

        with SessionLocal.begin() as db:

            configure_transaction(db)

            other_data = create_test_restaurant(
                db,
                "CONCURRENCY",
            )

        first_job_id = prepare_jobs(
            data
        )[0]

        second_job_id = prepare_jobs(
            other_data
        )[0]

        first_claim = claim_and_commit(
            WORKER_A
        )

        second_claim = claim_and_commit(
            WORKER_B
        )

        assert first_claim is not None

        assert second_claim is not None

        assert first_claim.job_id == first_job_id

        assert second_claim.job_id == second_job_id

        # Cada restaurante solamente debe devolver
        # sus propias reservas.

        first_reservations = get_reservations(
            data.restaurant_id
        )

        second_reservations = get_reservations(
            other_data.restaurant_id
        )

        assert len(first_reservations) == 1

        assert len(second_reservations) == 1

        assert (
            first_reservations[0].job_id
            == first_job_id
        )

        assert (
            second_reservations[0].job_id
            == second_job_id
        )

        # Intentar recuperar un trabajo utilizando
        # el restaurant_id de otro restaurante.

        invalid_reservation = replace(
            first_reservations[0],
            restaurant_id=(
                other_data.restaurant_id
            ),
        )

        expect_recovery_conflict(
            invalid_reservation
        )

        # Recuperar solamente el primer trabajo.

        recover_and_commit(
            first_reservations[0]
        )

        first_job = read_job(first_job_id)

        second_job = read_job(second_job_id)

        assert (
            first_job["status"]
            == PrintJobStatus.UNCERTAIN
        )

        assert (
            second_job["status"]
            == PrintJobStatus.PROCESSING
        )

        assert (
            second_job["claim_token"]
            == second_claim.claim_token
        )

    finally:

        if other_data is not None:

            cleanup_restaurant(other_data)

# -------------------------------------------------------
# 8. UNCERTAIN bloquea solamente su impresora
# -------------------------------------------------------

def test_recovery_preserves_fifo(
    data: TestRestaurantData,
):

    kitchen_jobs = prepare_jobs(
        data,
        quantity=2,
        printer_number=1,
    )

    bar_job_id = prepare_jobs(
        data,
        quantity=1,
        printer_number=2,
    )[0]

    first_claim = claim_and_commit(
        WORKER_A
    )

    assert first_claim is not None

    assert (
        first_claim.job_id
        == kitchen_jobs[0]
    )

    reservation = get_reservations()[0]

    recover_and_commit(reservation)

    # La impresora de cocina queda bloqueada,
    # pero la segunda impresora sigue disponible.

    second_claim = claim_and_commit(
        WORKER_B
    )

    assert second_claim is not None

    assert second_claim.job_id == bar_job_id

    finish_claim(second_claim)

    # No debe reservarse la segunda comanda
    # de cocina.

    assert claim_and_commit(WORKER_B) is None

    first_job = read_job(kitchen_jobs[0])

    second_job = read_job(kitchen_jobs[1])

    assert (
        first_job["status"]
        == PrintJobStatus.UNCERTAIN
    )

    assert (
        second_job["status"]
        == PrintJobStatus.PENDING
    )

    assert second_job["attempts"] == 0


# -------------------------------------------------------
# 9. Rollback de una recuperación
# -------------------------------------------------------

def test_recovery_rollback(
    data: TestRestaurantData,
):

    reservation = prepare_reservation(data)

    with SessionLocal() as db:

        configure_transaction(db)

        service = PrintRecoveryService(db)

        service.recover_abandoned(
            reservation
        )

        # Comprobar estado dentro de la transacción.

        status = db.execute(
            select(PrintJob.status)
            .where(
                PrintJob.id
                == reservation.job_id
            )
        ).scalar_one()

        assert (
            status
            == PrintJobStatus.UNCERTAIN
        )

        # Comprobar estado desde otra sesión.

        persisted = read_job(
            reservation.job_id
        )

        assert (
            persisted["status"]
            == PrintJobStatus.PROCESSING
        )

        db.rollback()

    # Comprobar nuevamente desde una sesión nueva.

    job = read_job(
        reservation.job_id
    )

    assert (
        job["status"]
        == PrintJobStatus.PROCESSING
    )

    assert (
        job["claim_token"]
        == reservation.claim_token
    )

    assert (
        job["worker_id"]
        == reservation.worker_id
    )

    assert (
        job["attempts"]
        == reservation.attempts
    )

    # Ahora recuperar y confirmar.

    recover_and_commit(reservation)

    job = read_job(
        reservation.job_id
    )

    assert (
        job["status"]
        == PrintJobStatus.UNCERTAIN
    )

def main() -> int:

    print("=" * 65)

    print(
        "MARCHA - PRUEBAS DE RECUPERACIÓN"
    )

    print("=" * 65)

    ensure_empty_database()

    runner = ConcurrencyTestRunner()

    runner.run(
        "Cola vacía sin reservas",
        test_empty_queue,
    )

    runner.run(
        "Listar únicamente trabajos PROCESSING",
        test_list_processing,
    )

    runner.run(
        "Recuperar reserva como UNCERTAIN",
        test_recover_abandoned,
    )

    runner.run(
        "Rechazar token incorrecto",
        test_invalid_token,
    )

    runner.run(
        "Rechazar recuperación de trabajo SENT",
        test_finished_job,
    )

    runner.run(
        "Impedir doble recuperación",
        test_duplicate_recovery,
    )

    runner.run(
        "Aislamiento entre restaurantes",
        test_restaurant_isolation,
    )

    runner.run(
        "Recuperación conserva FIFO",
        test_recovery_preserves_fifo,
    )

    runner.run(
        "Rollback revierte recuperación",
        test_recovery_rollback,
    )

    ensure_empty_database()

    print()

    print("LIMPIEZA FINAL COMPLETADA")

    runner.summary()

    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())