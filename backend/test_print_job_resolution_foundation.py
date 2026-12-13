from datetime import timedelta

from tempfile import TemporaryDirectory

from unittest.mock import Mock, patch

from sqlalchemy import select, func, text

from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal

from app.models.enums import PrintJobStatus

from app.models.print_job import PrintJob

from app.models.print_job_action import PrintJobAction

from app.domain.printing.print_queue_service import (
    PrintQueueService,
)

from app.domain.printing.print_job_policy import (
    is_resolved,
)

from app.domain.errors.error_codes import ErrorCode

from app.services.print_worker import PrintWorker

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.exceptions import (
    PrinterConnectionError,
)

from test_printer_configuration import (
    update_printer,
)

from test_print_queue_concurrency import (
    ConcurrencyTestRunner,
    ensure_empty_database,
    configure_transaction,
    prepare_jobs,
    claim_and_commit,
    finish_claim,
    read_job,
)


WORKER_ID = "RESOLUTION_FOUNDATION_WORKER"


# -------------------------------------------------------
# Leer información de intentos
# -------------------------------------------------------

def read_retry_metadata(job_id):

    with SessionLocal() as db:

        configure_transaction(db)

        job = db.get(
            PrintJob,
            job_id,
        )

        assert job is not None

        return {
            "status": job.status,

            "attempts": job.attempts,

            "max_attempts": job.max_attempts,

            "retry_cycle_start_attempt": (
                job.retry_cycle_start_attempt
            ),

            "authorized_resend": (
                job.authorized_resend
            ),

            "next_attempt_at": (
                job.next_attempt_at
            ),

            "finished_at": job.finished_at,

            "sent_at": job.sent_at,
        }


# -------------------------------------------------------
# Preparar nuevo ciclo de reintentos
# -------------------------------------------------------

def configure_retry_cycle(
    job_id,
    attempts=6,
    max_attempts=12,
    authorized_resend=False,
):

    with SessionLocal.begin() as db:

        configure_transaction(db)

        job = db.get(
            PrintJob,
            job_id,
        )

        assert job is not None

        job.attempts = attempts

        job.max_attempts = max_attempts

        job.retry_cycle_start_attempt = attempts

        job.authorized_resend = authorized_resend

        db.flush()


# -------------------------------------------------------
# Adelantar disponibilidad de trabajo
# -------------------------------------------------------

def make_available(job_id):

    with SessionLocal.begin() as db:

        configure_transaction(db)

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


# -------------------------------------------------------
# Simular confirmación administrativa
# -------------------------------------------------------

def simulate_confirmation(job_id):

    with SessionLocal.begin() as db:

        configure_transaction(db)

        job = db.get(
            PrintJob,
            job_id,
        )

        job.status = PrintJobStatus.CONFIRMED

        job.finished_at = db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

        job.sent_at = None

        job.worker_id = None

        job.claim_token = None


# -------------------------------------------------------
# Programar un reintento y medir la demora
# -------------------------------------------------------

def schedule_retry(claim):

    with SessionLocal.begin() as db:

        configure_transaction(db)

        queue = PrintQueueService(db)

        before = db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

        status = queue.schedule_retry(
            claim,
            ErrorCode.PRINTER_CONNECTION_FAILED.value,
            "Simulated connection failure",
        )

        job = db.get(
            PrintJob,
            claim.job_id,
        )

        after = db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

        return (
            status,
            job.next_attempt_at,
            before,
            after,
        )


def assert_retry_delay(
    result,
    expected_seconds,
):

    status, next_attempt, before, after = result

    assert status == PrintJobStatus.RETRY_WAIT

    expected = timedelta(
        seconds=expected_seconds
    )

    assert (
        before + expected
        <= next_attempt
        <= after + expected
    ), (
        f"Demora esperada: {expected_seconds}s; "
        f"next_attempt_at: {next_attempt}"
    )

# -------------------------------------------------------
# 1. Valores predeterminados de nuevos trabajos
# -------------------------------------------------------

def test_new_job_defaults(data):

    job_id = prepare_jobs(data)[0]

    job = read_retry_metadata(job_id)

    assert job["attempts"] == 0

    assert job["retry_cycle_start_attempt"] == 0

    assert job["authorized_resend"] is False


# -------------------------------------------------------
# 2. CONFIRMED permite avanzar en la cola
# -------------------------------------------------------

def test_confirmed_releases_fifo(data):

    job_ids = prepare_jobs(
        data,
        quantity=2,
    )

    simulate_confirmation(
        job_ids[0]
    )

    assert is_resolved(
        PrintJobStatus.CONFIRMED
    )

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.job_id == job_ids[1]

    finish_claim(claim)

    first = read_retry_metadata(
        job_ids[0]
    )

    assert (
        first["status"]
        == PrintJobStatus.CONFIRMED
    )

    assert first["sent_at"] is None

    assert first["finished_at"] is not None

    assert (
        read_job(job_ids[1])["status"]
        == PrintJobStatus.SENT
    )


# -------------------------------------------------------
# 3. CONFIRMED permite modificar configuración técnica
# -------------------------------------------------------

def test_confirmed_allows_configuration(data):

    job_id = prepare_jobs(data)[0]

    simulate_confirmation(job_id)

    with TemporaryDirectory() as directory:

        with patch.dict(
            "os.environ",
            {
                "PRINTER_LOCK_DIR": directory,
            },
        ):

            printer = update_printer(
                data,
                host="192.0.2.50",
            )

    assert printer["host"] == "192.0.2.50"

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.CONFIRMED
    )


# -------------------------------------------------------
# 4. Una cola con trabajos CONFIRMED queda resuelta
# -------------------------------------------------------

def test_confirmed_not_claimable(data):

    job_id = prepare_jobs(data)[0]

    simulate_confirmation(job_id)

    assert claim_and_commit(WORKER_ID) is None

    job = read_retry_metadata(job_id)

    assert (
        job["status"]
        == PrintJobStatus.CONFIRMED
    )

    assert job["attempts"] == 0

# -------------------------------------------------------
# 5. Primer intento del nuevo ciclo
# -------------------------------------------------------

def test_restart_backoff(data):

    job_id = prepare_jobs(data)[0]

    configure_retry_cycle(job_id)

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.attempt == 7

    result = schedule_retry(claim)

    assert_retry_delay(
        result,
        expected_seconds=1,
    )

    job = read_retry_metadata(job_id)

    assert job["attempts"] == 7

    assert job["max_attempts"] == 12

    assert (
        job["retry_cycle_start_attempt"]
        == 6
    )


# -------------------------------------------------------
# 6. Segundo intento del nuevo ciclo
# -------------------------------------------------------

def test_second_cycle_retry(data):

    job_id = prepare_jobs(data)[0]

    configure_retry_cycle(job_id)

    first = claim_and_commit(WORKER_ID)

    assert first is not None

    assert_retry_delay(
        schedule_retry(first),
        expected_seconds=1,
    )

    make_available(job_id)

    second = claim_and_commit(WORKER_ID)

    assert second is not None

    assert second.attempt == 8

    assert_retry_delay(
        schedule_retry(second),
        expected_seconds=2,
    )


# -------------------------------------------------------
# 7. Agotar el presupuesto ampliado
# -------------------------------------------------------

def test_extended_budget_exhaustion(data):

    job_id = prepare_jobs(data)[0]

    configure_retry_cycle(
        job_id,
        attempts=6,
        max_attempts=8,
    )

    first = claim_and_commit(WORKER_ID)

    assert first is not None

    assert first.attempt == 7

    assert_retry_delay(
        schedule_retry(first),
        expected_seconds=1,
    )

    make_available(job_id)

    second = claim_and_commit(WORKER_ID)

    assert second is not None

    assert second.attempt == 8

    status, *_ = schedule_retry(second)

    assert status == PrintJobStatus.FAILED

    job = read_retry_metadata(job_id)

    assert job["attempts"] == 8

    assert job["max_attempts"] == 8

    assert (
        job["retry_cycle_start_attempt"]
        == 6
    )

    assert job["finished_at"] is not None


# -------------------------------------------------------
# 8. Contención física conserva presupuesto del ciclo
# -------------------------------------------------------

def test_busy_does_not_consume_cycle(data):

    job_id = prepare_jobs(data)[0]

    configure_retry_cycle(job_id)

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.attempt == 7

    with SessionLocal.begin() as db:

        configure_transaction(db)

        queue = PrintQueueService(db)

        queue.defer_busy(
            claim,
            "Simulated printer contention",
        )

    job = read_retry_metadata(job_id)

    assert (
        job["status"]
        == PrintJobStatus.RETRY_WAIT
    )

    assert job["attempts"] == 6

    assert (
        job["retry_cycle_start_attempt"]
        == 6
    )

    make_available(job_id)

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.attempt == 7

    assert_retry_delay(
        schedule_retry(claim),
        expected_seconds=1,
    )


# -------------------------------------------------------
# 9. Fallo temporal de BD conserva el ciclo
# -------------------------------------------------------

def test_database_deferral_preserves_cycle(data):

    job_id = prepare_jobs(data)[0]

    configure_retry_cycle(job_id)

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    with SessionLocal.begin() as db:

        configure_transaction(db)

        queue = PrintQueueService(db)

        queue.defer_before_send(
            claim=claim,
            error_code=(
                ErrorCode
                .PRINT_JOB_DATABASE_UNAVAILABLE
            ),
            error_message="Simulated database failure",
            delay_seconds=2,
        )

    job = read_retry_metadata(job_id)

    assert job["attempts"] == 6

    assert (
        job["retry_cycle_start_attempt"]
        == 6
    )

    assert (
        job["status"]
        == PrintJobStatus.RETRY_WAIT
    )

# -------------------------------------------------------
# 10. La reserva conserva la autorización de reenvío
# -------------------------------------------------------

def test_claim_preserves_resend_flag(data):

    job_id = prepare_jobs(data)[0]

    configure_retry_cycle(
        job_id,
        authorized_resend=True,
    )

    claim = claim_and_commit(WORKER_ID)

    assert claim is not None

    assert claim.job_id == job_id

    assert claim.authorized_resend is True

    assert claim.reprint is False


# -------------------------------------------------------
# Construir trabajador simulado
# -------------------------------------------------------

def build_worker():

    driver = Mock()

    factory = Mock(
        spec=PrinterFactory
    )

    factory.create.return_value = driver

    worker = PrintWorker(
        printer_factory=factory,
        worker_id=WORKER_ID,
    )

    return worker, driver


# -------------------------------------------------------
# 11. El documento enviado contiene la advertencia
# -------------------------------------------------------

def test_worker_adds_resend_notice(data):

    job_id = prepare_jobs(data)[0]

    configure_retry_cycle(
        job_id,
        authorized_resend=True,
    )

    worker, driver = build_worker()

    assert worker.run_once() is True

    driver.print_document.assert_called_once()

    document = (
        driver.print_document.call_args.args[0]
    )

    printed_text = document.to_plain_text()

    assert (
        "REENVÍO AUTORIZADO"
        in printed_text
    )

    assert (
        "POSIBLE IMPRESIÓN DUPLICADA"
        in printed_text
    )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.SENT

    assert job["authorized_resend"] is True

    assert job["attempts"] == 7


# -------------------------------------------------------
# 12. Las comandas ordinarias no contienen advertencia
# -------------------------------------------------------

def test_normal_document_has_no_notice(data):

    job_id = prepare_jobs(data)[0]

    worker, driver = build_worker()

    assert worker.run_once() is True

    driver.print_document.assert_called_once()

    document = (
        driver.print_document.call_args.args[0]
    )

    printed_text = document.to_plain_text()

    assert (
        "REENVÍO AUTORIZADO"
        not in printed_text
    )

    assert (
        "POSIBLE IMPRESIÓN DUPLICADA"
        not in printed_text
    )

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.SENT
    )


# -------------------------------------------------------
# 13. Un fallo de conexión conserva la advertencia
# -------------------------------------------------------

def test_resend_notice_survives_retry(data):

    job_id = prepare_jobs(data)[0]

    configure_retry_cycle(
        job_id,
        authorized_resend=True,
    )

    worker, driver = build_worker()

    driver.print_document.side_effect = (
        PrinterConnectionError(
            "Simulated connection failure"
        )
    )

    assert worker.run_once() is True

    job = read_retry_metadata(job_id)

    assert (
        job["status"]
        == PrintJobStatus.RETRY_WAIT
    )

    assert job["authorized_resend"] is True

    driver.print_document.side_effect = None

    make_available(job_id)

    assert worker.run_once() is True

    assert driver.print_document.call_count == 2

    for call in driver.print_document.call_args_list:

        document = call.args[0]

        assert (
            "REENVÍO AUTORIZADO"
            in document.to_plain_text()
        )

    job = read_retry_metadata(job_id)

    assert job["status"] == PrintJobStatus.SENT

    assert job["authorized_resend"] is True

    assert job["attempts"] == 8

# -------------------------------------------------------
# Esperar violación de una restricción
# -------------------------------------------------------

def expect_constraint(
    action,
    expected_constraint,
):

    try:

        action()

    except IntegrityError as exc:

        constraint_name = getattr(
            getattr(exc.orig, "diag", None),
            "constraint_name",
            None,
        )

        assert (
            constraint_name
            == expected_constraint
        ), (
            f"Esperada: {expected_constraint}; "
            f"obtenida: {constraint_name}"
        )

    else:

        raise AssertionError(
            f"No se produjo {expected_constraint}"
        )


# -------------------------------------------------------
# 14. Rechazar inicio de ciclo inconsistente
# -------------------------------------------------------

def test_invalid_retry_cycle_start(data):

    job_id = prepare_jobs(data)[0]

    for invalid_value in (-1, 1):

        def invalid_update():

            with SessionLocal.begin() as db:

                configure_transaction(db)

                job = db.get(
                    PrintJob,
                    job_id,
                )

                assert job.attempts == 0

                job.retry_cycle_start_attempt = (
                    invalid_value
                )

                db.flush()

        expect_constraint(
            invalid_update,
            "ck_print_job_retry_cycle_start",
        )

    job = read_retry_metadata(job_id)

    assert (
        job["retry_cycle_start_attempt"]
        == 0
    )


# -------------------------------------------------------
# 15. CONFIRMED requiere fecha de finalización
# -------------------------------------------------------

def test_confirmed_requires_finished_at(data):

    job_id = prepare_jobs(data)[0]

    def invalid_confirmation():

        with SessionLocal.begin() as db:

            configure_transaction(db)

            job = db.get(
                PrintJob,
                job_id,
            )

            job.status = (
                PrintJobStatus.CONFIRMED
            )

            job.finished_at = None

            db.flush()

    expect_constraint(
        invalid_confirmation,
        "ck_print_job_confirmed_finished_at",
    )

    assert (
        read_job(job_id)["status"]
        == PrintJobStatus.PENDING
    )


# -------------------------------------------------------
# 16. El nuevo enum funciona también en auditoría
# -------------------------------------------------------

def test_audit_supports_confirmed(data):

    from test_print_job_action_model import (
        insert_action,
    )

    from app.models.enums import (
        PrintJobActionType,
    )

    job_id = prepare_jobs(data)[0]

    # No confirmamos esta transacción.
    # Solo comprobamos que el enum compartido
    # admite CONFIRMED en ambas columnas.

    with SessionLocal() as db:

        configure_transaction(db)

        try:

            action = insert_action(
                db,
                data,
                job_id,
                action_type=(
                    PrintJobActionType
                    .CONFIRM_DELIVERY
                ),
                previous_status=(
                    PrintJobStatus.UNCERTAIN
                ),
                resulting_status=(
                    PrintJobStatus.CONFIRMED
                ),
            )

            assert action.id > 0

            assert (
                action.resulting_status
                == PrintJobStatus.CONFIRMED
            )

            db.refresh(action)

            assert (
                action.resulting_status
                == PrintJobStatus.CONFIRMED
            )

        finally:

            db.rollback()

def main() -> int:

    print("=" * 65)

    print(
        "MARCHA - FUNDAMENTOS DE RESOLUCIÓN ADMINISTRATIVA"
    )

    print("=" * 65)

    ensure_empty_database()

    with SessionLocal() as db:

        configure_transaction(db)

        assert db.execute(
            select(func.count(PrintJobAction.id))
        ).scalar_one() == 0

    runner = ConcurrencyTestRunner()

    runner.run(
        "Valores predeterminados de nuevos trabajos",
        test_new_job_defaults,
    )

    runner.run(
        "CONFIRMED libera la cola FIFO",
        test_confirmed_releases_fifo,
    )

    runner.run(
        "CONFIRMED permite cambios de configuración",
        test_confirmed_allows_configuration,
    )

    runner.run(
        "CONFIRMED no puede reservarse",
        test_confirmed_not_claimable,
    )

    runner.run(
        "Nuevo ciclo reinicia backoff",
        test_restart_backoff,
    )

    runner.run(
        "Segundo intento del nuevo ciclo",
        test_second_cycle_retry,
    )

    runner.run(
        "Agotar presupuesto ampliado",
        test_extended_budget_exhaustion,
    )

    runner.run(
        "Contención conserva presupuesto del ciclo",
        test_busy_does_not_consume_cycle,
    )

    runner.run(
        "Fallo temporal de BD conserva ciclo",
        test_database_deferral_preserves_cycle,
    )

    runner.run(
        "Reserva conserva autorización de reenvío",
        test_claim_preserves_resend_flag,
    )

    runner.run(
        "PrintWorker agrega aviso de reenvío",
        test_worker_adds_resend_notice,
    )

    runner.run(
        "Comanda ordinaria sin aviso de reenvío",
        test_normal_document_has_no_notice,
    )

    runner.run(
        "Aviso de reenvío sobrevive a reintentos",
        test_resend_notice_survives_retry,
    )

    runner.run(
        "Rechazar inicio de ciclo inconsistente",
        test_invalid_retry_cycle_start,
    )

    runner.run(
        "CONFIRMED requiere fecha de finalización",
        test_confirmed_requires_finished_at,
    )

    runner.run(
        "Auditoría admite estado CONFIRMED",
        test_audit_supports_confirmed,
    )

    ensure_empty_database()

    with SessionLocal() as db:

        configure_transaction(db)

        assert db.execute(
            select(func.count(PrintJobAction.id))
        ).scalar_one() == 0

    print()

    print("LIMPIEZA FINAL COMPLETADA")

    runner.summary()

    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())