from datetime import timedelta

from threading import Thread, Event

from unittest.mock import Mock, patch

from sqlalchemy import select, func
from sqlalchemy.exc import OperationalError

from app.db.session import SessionLocal

from app.models.print_job import PrintJob
from app.models.enums import PrintJobStatus

from app.domain.errors.error_codes import ErrorCode

from app.services.print_worker import PrintWorker

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from test_print_worker_lifecycle import (
    wait_until,
)

from test_print_queue_concurrency import (
    ConcurrencyTestRunner,
    ensure_empty_database,
    configure_transaction,
    prepare_jobs,
    read_job,
)


# -----------------------------------------------------------
# Construir trabajador con driver simulado
# -----------------------------------------------------------

def build_worker():

    driver = Mock()

    factory = Mock(
        spec=PrinterFactory
    )

    factory.create.return_value = driver

    worker = PrintWorker(
        printer_factory=factory,
        worker_id="AUTONOMOUS_TEST_WORKER",
    )

    worker.POLL_INTERVAL = 0.05

    worker.ERROR_POLL_INTERVAL = 0.05

    return worker, driver


# -----------------------------------------------------------
# Iniciar hilo
# -----------------------------------------------------------

def start_worker(worker):

    thread = Thread(
        target=worker.run,
        daemon=False,
    )

    thread.start()

    return thread


# -----------------------------------------------------------
# Detener hilo
# -----------------------------------------------------------

def stop_worker(worker, thread):

    worker.stop()

    thread.join(timeout=15)

    assert not thread.is_alive(), (
        "El trabajador no terminó"
    )


# -----------------------------------------------------------
# 1. Detectar trabajos creados después de iniciar
# -----------------------------------------------------------

def test_autonomous_processing(data):

    worker, driver = build_worker()

    thread = start_worker(worker)

    try:

        # El trabajador comienza con la cola vacía.

        assert wait_until(
            lambda: (
                worker.monitor.snapshot(True)[
                    "completed_cycles"
                ] >= 2
            )
        )

        # Crear una comanda cuando el trabajador
        # ya está funcionando.

        job_id = prepare_jobs(data)[0]

        # No llamar run_once().

        assert wait_until(
            lambda: (
                read_job(job_id)["status"]
                == PrintJobStatus.SENT
            ),
            timeout=10,
        )

        job = read_job(job_id)

        assert job["attempts"] == 1

        driver.print_document.assert_called_once()

    finally:

        stop_worker(worker, thread)


# -----------------------------------------------------------
# 2. Apagado durante transmisión
# -----------------------------------------------------------

def test_shutdown_during_transmission(data):

    job_ids = prepare_jobs(
        data,
        quantity=2,
    )

    entered = Event()

    release = Event()

    worker, driver = build_worker()

    def simulated_send(*args, **kwargs):

        entered.set()

        if not release.wait(timeout=10):

            raise RuntimeError(
                "Test did not release transmission"
            )

    driver.print_document.side_effect = simulated_send

    thread = start_worker(worker)

    try:

        assert entered.wait(timeout=10)

        first = read_job(job_ids[0])

        assert (
            first["status"]
            == PrintJobStatus.PROCESSING
        )

        assert (
            worker.monitor.snapshot(True)["phase"]
            == "transmitting"
        )

        # Solicitar apagado durante la transmisión.

        worker.stop()

        assert thread.is_alive()

    finally:

        release.set()

        stop_worker(worker, thread)

    # El primero debe finalizar normalmente.

    first = read_job(job_ids[0])

    assert first["status"] == PrintJobStatus.SENT

    # El segundo no debe reservarse.

    second = read_job(job_ids[1])

    assert second["status"] == PrintJobStatus.PENDING

    assert second["attempts"] == 0

    driver.print_document.assert_called_once()


# -----------------------------------------------------------
# 3. Continuar trabajos después de reiniciar trabajador
# -----------------------------------------------------------

def test_worker_restart(data):

    job_ids = prepare_jobs(
        data,
        quantity=2,
    )

    # Primera instancia: procesa una comanda
    # y solicita su propia detención.

    worker_a, driver_a = build_worker()

    def first_send(*args, **kwargs):

        worker_a.stop()

    driver_a.print_document.side_effect = first_send

    thread_a = start_worker(worker_a)

    try:

        thread_a.join(timeout=10)

        assert not thread_a.is_alive()

    finally:

        stop_worker(worker_a, thread_a)

    assert (
        read_job(job_ids[0])["status"]
        == PrintJobStatus.SENT
    )

    assert (
        read_job(job_ids[1])["status"]
        == PrintJobStatus.PENDING
    )

    driver_a.print_document.assert_called_once()

    # Segunda instancia: procesa lo que quedó pendiente.

    worker_b, driver_b = build_worker()

    thread_b = start_worker(worker_b)

    try:

        assert wait_until(
            lambda: (
                read_job(job_ids[1])["status"]
                == PrintJobStatus.SENT
            ),
            timeout=10,
        )

    finally:

        stop_worker(worker_b, thread_b)

    driver_b.print_document.assert_called_once()

    assert read_job(job_ids[0])["attempts"] == 1

    assert read_job(job_ids[1])["attempts"] == 1


# -----------------------------------------------------------
# 4. Fallo de BD antes de transmitir no consume intento
# -----------------------------------------------------------

def test_database_preparation_failure(data):

    job_id = prepare_jobs(data)[0]

    worker, driver = build_worker()

    error = OperationalError(
        "SELECT printers",
        {},
        Exception("Simulated database failure"),
    )

    with patch.object(
        worker,
        "_prepare_print",
        side_effect=error,
    ):

        assert worker.run_once() is True

    job = read_job(job_id)

    assert job["status"] == PrintJobStatus.RETRY_WAIT

    assert job["attempts"] == 0

    driver.print_document.assert_not_called()

    # Comprobar motivo persistido y adelantar
    # el vencimiento del reintento.

    with SessionLocal.begin() as db:

        configure_transaction(db)

        persisted = db.get(
            PrintJob,
            job_id,
        )

        assert persisted.last_error_code == (
            ErrorCode.PRINT_JOB_DATABASE_UNAVAILABLE.value
        )

        now = db.execute(
            select(func.clock_timestamp())
        ).scalar_one()

        persisted.next_attempt_at = (
            now - timedelta(seconds=1)
        )

    # Iniciar ciclo autónomo con la preparación real.

    thread = start_worker(worker)

    try:

        assert wait_until(
            lambda: (
                read_job(job_id)["status"]
                == PrintJobStatus.SENT
            ),
            timeout=10,
        )

    finally:

        stop_worker(worker, thread)

    assert read_job(job_id)["attempts"] == 1

    driver.print_document.assert_called_once()


# -----------------------------------------------------------
# Programa principal
# -----------------------------------------------------------

def main() -> int:

    ensure_empty_database()

    runner = ConcurrencyTestRunner()

    runner.run(
        "Procesamiento autónomo de nuevos trabajos",
        test_autonomous_processing,
    )

    runner.run(
        "Apagado durante transmisión",
        test_shutdown_during_transmission,
    )

    runner.run(
        "Continuidad después de reiniciar trabajador",
        test_worker_restart,
    )

    runner.run(
        "Fallo temporal de BD antes de transmitir",
        test_database_preparation_failure,
    )

    ensure_empty_database()

    print()

    print("LIMPIEZA FINAL COMPLETADA")

    runner.summary()

    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())