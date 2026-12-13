from datetime import timedelta

from unittest.mock import Mock

from sqlalchemy import select, func

from app.db.session import SessionLocal

from app.models.enums import PrintJobStatus

from app.models.print_job import PrintJob

from app.services.print_worker import PrintWorker

from app.infrastructure.printing.printer_factory import (
    PrinterFactory,
)

from app.infrastructure.printing.exceptions import (
    PrinterConnectionError,
    PrinterSendError,
)

from test_print_job_model_manual import (
    TestRestaurantData,
)

from test_print_queue_concurrency import (
    ConcurrencyTestRunner,
    ensure_empty_database,
    configure_transaction,
    prepare_jobs,
    read_job,
)


# -------------------------------------------------------
# Crear trabajador con driver simulado
# -------------------------------------------------------

def build_worker():

    factory = Mock(
        spec=PrinterFactory
    )

    driver = Mock()

    factory.create.return_value = driver

    worker = PrintWorker(
        printer_factory=factory,
        worker_id="INTEGRATION_TEST_WORKER",
    )

    return worker, driver


# -------------------------------------------------------
# 1. Recorrido completo exitoso
# -------------------------------------------------------

def test_success(
    data: TestRestaurantData,
):

    job_id = prepare_jobs(data)[0]

    worker, driver = build_worker()

    assert worker.run_once() is True

    job = read_job(job_id)

    assert job["status"] == PrintJobStatus.SENT

    assert job["attempts"] == 1

    assert job["sent_at"] is not None

    assert job["claim_token"] is None

    driver.print_document.assert_called_once()

    document = (
        driver.print_document.call_args.args[0]
    )

    text = document.to_plain_text()

    assert "MESA 1" in text

    assert "Milanesa napolitana" in text


# -------------------------------------------------------
# 2. Fallo de conexión y recuperación
# -------------------------------------------------------

def test_retry(
    data: TestRestaurantData,
):

    job_id = prepare_jobs(data)[0]

    worker, driver = build_worker()

    driver.print_document.side_effect = [
        PrinterConnectionError(
            "Simulated timeout"
        ),
        None,
    ]

    # Primer intento: error de conexión.

    assert worker.run_once() is True

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.RETRY_WAIT
    )

    assert job["attempts"] == 1

    # Adelantar vencimiento del próximo intento.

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

        db.flush()

    # Segundo intento: exitoso.

    assert worker.run_once() is True

    job = read_job(job_id)

    assert job["status"] == PrintJobStatus.SENT

    assert job["attempts"] == 2

    assert (
        driver.print_document.call_count == 2
    )


# -------------------------------------------------------
# 3. Envío incierto sin reintento automático
# -------------------------------------------------------

def test_uncertain(
    data: TestRestaurantData,
):

    job_id = prepare_jobs(data)[0]

    worker, driver = build_worker()

    driver.print_document.side_effect = (
        PrinterSendError(
            "Simulated transmission failure"
        )
    )

    assert worker.run_once() is True

    job = read_job(job_id)

    assert (
        job["status"]
        == PrintJobStatus.UNCERTAIN
    )

    assert job["attempts"] == 1

    # No debe volver a reservarse.

    assert worker.run_once() is False

    driver.print_document.assert_called_once()


# -------------------------------------------------------
# 4. Procesamiento FIFO de varias comandas
# -------------------------------------------------------

def test_fifo(
    data: TestRestaurantData,
):

    job_ids = prepare_jobs(
        data,
        quantity=3,
    )

    worker, driver = build_worker()

    for current_id in job_ids:

        assert worker.run_once() is True

        job = read_job(current_id)

        assert (
            job["status"]
            == PrintJobStatus.SENT
        )

        assert job["attempts"] == 1

    assert worker.run_once() is False

    assert (
        driver.print_document.call_count == 3
    )


# -------------------------------------------------------
# Programa principal
# -------------------------------------------------------

def main() -> int:

    ensure_empty_database()

    runner = ConcurrencyTestRunner()

    runner.run(
        "PrintWorker - recorrido completo exitoso",
        test_success,
    )

    runner.run(
        "PrintWorker - fallo de conexión y recuperación",
        test_retry,
    )

    runner.run(
        "PrintWorker - envío incierto sin reimpresión",
        test_uncertain,
    )

    runner.run(
        "PrintWorker - procesamiento FIFO",
        test_fifo,
    )

    ensure_empty_database()

    runner.summary()

    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":

    raise SystemExit(main())